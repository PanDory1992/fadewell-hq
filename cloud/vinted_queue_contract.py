"""Durable reference queue for Gateway v2: SQLite, offline tests only.

No network, credentials, or HQ writes. PostgreSQL must implement the same
transactional invariants before live workers are enabled. All times are
integer UTC epoch seconds from a trusted worker clock (DB clock in production).
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import sqlite3
from typing import Iterator
from uuid import uuid4

from vinted_gateway_v2 import CAPABILITIES, Kind, Health, classify_response


@dataclass(frozen=True)
class Lease:
    id: str
    scope: str
    capability: str
    attempt: int
    token: str
    expires: int


class Queue:
    """One connection per worker. BEGIN IMMEDIATE serializes queue transitions.

    Only reads enter this reference queue. The current model intentionally
    uses one conservative account scope for all Vinted calls. No payloads,
    cookies, HTTP bodies or sensitive remote response content are stored here.
    """
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS scopes (
                scope TEXT PRIMARY KEY, health TEXT NOT NULL DEFAULT 'unknown',
                blocked INTEGER NOT NULL DEFAULT 0, release_at INTEGER,
                last_success INTEGER, last_error INTEGER, generation INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, scope TEXT NOT NULL REFERENCES scopes(scope),
                capability TEXT NOT NULL, work_key TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('queued','running','done','failed')),
                created INTEGER NOT NULL, next_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, token TEXT, expires INTEGER,
                error TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS active_work
                ON jobs(scope, capability, work_key) WHERE state IN ('queued','running');
            CREATE UNIQUE INDEX IF NOT EXISTS one_running
                ON jobs(scope) WHERE state='running';
            CREATE TABLE IF NOT EXISTS requests (
                scope TEXT NOT NULL, request_key TEXT NOT NULL, job_id TEXT NOT NULL REFERENCES jobs(id),
                capability TEXT NOT NULL, work_key TEXT NOT NULL, PRIMARY KEY(scope,request_key)
            );
        """)

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def enqueue(self, scope: str, capability: str, work_key: str, request_key: str, now: int) -> str:
        if CAPABILITIES.get(capability) is not Kind.READ:
            raise PermissionError("read capabilities only")
        if not all(isinstance(x, str) and 0 < len(x) <= 128 for x in (scope, work_key, request_key)):
            raise ValueError("invalid opaque identifiers")
        with self.tx() as db:
            db.execute("INSERT OR IGNORE INTO scopes(scope) VALUES (?)", (scope,))
            prev = db.execute("SELECT * FROM requests WHERE scope=? AND request_key=?", (scope, request_key)).fetchone()
            if prev:
                if (prev['capability'], prev['work_key']) != (capability, work_key):
                    raise ValueError("idempotency key conflict")
                return prev['job_id']
            active = db.execute("SELECT id FROM jobs WHERE scope=? AND capability=? AND work_key=? AND state IN ('queued','running')",
                                (scope, capability, work_key)).fetchone()
            job_id = active['id'] if active else str(uuid4())
            if not active:
                db.execute("INSERT INTO jobs(id,scope,capability,work_key,state,created,next_at) VALUES (?,?,?,?,'queued',?,?)",
                           (job_id, scope, capability, work_key, now, now))
            db.execute("INSERT INTO requests VALUES (?,?,?,?,?)", (scope, request_key, job_id, capability, work_key))
            return job_id

    def claim(self, scope: str, now: int, ttl: int = 120) -> Lease | None:
        if not 1 <= ttl <= 900:
            raise ValueError("invalid lease duration")
        with self.tx() as db:
            state = db.execute("SELECT * FROM scopes WHERE scope=?", (scope,)).fetchone()
            if not state:
                return None
            if state['blocked']:
                if state['health'] not in (Health.RATE_LIMITED.value, Health.TEMPORARY_ERROR.value) or state['release_at'] is None or now < state['release_at']:
                    return None
                db.execute("UPDATE scopes SET health='unknown',blocked=0,release_at=NULL WHERE scope=?", (scope,))
            # Expired work is never auto-reissued: an old worker may still be
            # in flight. An operator must resolve its unknown outcome first.
            running = db.execute("SELECT * FROM jobs WHERE scope=? AND state='running'", (scope,)).fetchone()
            if running:
                if running['expires'] <= now:
                    db.execute("UPDATE jobs SET state='failed',error='lease_expired',token=NULL,expires=NULL WHERE id=?", (running['id'],))
                    db.execute("UPDATE scopes SET health='temporary_error',blocked=1,last_error=?,generation=generation+1 WHERE scope=?", (now,scope))
                return None
            row = db.execute("SELECT * FROM jobs WHERE scope=? AND state='queued' AND next_at<=? ORDER BY created,id LIMIT 1", (scope,now)).fetchone()
            if row is None:
                return None
            token = str(uuid4())
            db.execute("UPDATE jobs SET state='running',attempts=attempts+1,token=?,expires=? WHERE id=?", (token,now+ttl,row['id']))
            return Lease(row['id'],scope,row['capability'],row['attempts']+1,token,now+ttl)

    def finish(self, lease: Lease, now: int, status: int | None, *, valid_complete_read: bool = False,
               retry_after: int | None = None) -> bool:
        """Atomic fenced completion; raw exceptions/bodies never persisted.

        False means stale/unaccepted result MUST NOT be published. True means
        result accepted into the queue only, not necessarily a successful read.
        """
        decision = classify_response(status, valid_complete_read=valid_complete_read)
        with self.tx() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=? AND scope=? AND state='running' AND token=? AND expires>?",
                             (lease.id,lease.scope,lease.token,now)).fetchone()
            if row is None:
                return False
            scope = db.execute("SELECT * FROM scopes WHERE scope=?", (lease.scope,)).fetchone()
            if scope['blocked']:
                return False
            health = decision.health.value
            if decision.health is Health.HEALTHY:
                db.execute("UPDATE jobs SET state='done',error=NULL,expires=NULL,token=NULL WHERE id=?", (lease.id,))
                db.execute("UPDATE scopes SET health=?,last_success=? WHERE scope=?", (health,now,lease.scope))
            else:
                retry = decision.retry_read and row['attempts'] < 3
                # Rate-limit releases are conservative and use a later
                # scheduler claim; no blind immediate retry. Missing header
                # defaults to 15 minutes. No automatic 401/403 release.
                rate = decision.health is Health.RATE_LIMITED
                delay = max(60, retry_after if type(retry_after) is int and retry_after >= 0 else 900) if rate else 60 * row['attempts']
                requeue = retry or (rate and row['attempts'] < 3)
                db.execute("UPDATE jobs SET state=?,error=?,next_at=?,expires=NULL,token=NULL WHERE id=?",
                           ('queued' if requeue else 'failed',health,now+delay,lease.id))
                timed_block = rate or decision.retry_read
                db.execute("UPDATE scopes SET health=?,blocked=?,release_at=?,last_error=?,generation=generation+1 WHERE scope=?",
                           (health,int(decision.blocks_scope or timed_block),now+delay if timed_block else None,now,lease.scope))
            return True

    def health(self, scope: str) -> dict | None:
        row = self.db.execute("SELECT * FROM scopes WHERE scope=?", (scope,)).fetchone()
        return dict(row) if row else None

    def job(self, job_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        # Never expose the fencing token in status responses.
        return {k: row[k] for k in row.keys() if k != 'token'}
