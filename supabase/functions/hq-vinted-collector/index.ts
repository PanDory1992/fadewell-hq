// RETIRED 21.12.2026 (Gateway v2, audit P0).
// This Edge function fetched Vinted directly from Supabase and was refused
// with HTTP 403 by Vinted's bot protection. The hourly collection now runs
// through pg_cron -> hq-github-scheduler -> vinted-cloud-sync.yml (mode
// "scheduled") -> cloud/vinted_snapshot_sync.py on the pinned
// figurophobia/vinted-mcp transport. Nothing schedules this function any more;
// it answers 410 so an old caller fails visibly instead of half-working.
Deno.serve(() => new Response(JSON.stringify({
  status: 'retired',
  replacement: 'vinted-cloud-sync.yml (mode scheduled) via hq-github-scheduler',
}), { status: 410, headers: { 'content-type': 'application/json' } }));
