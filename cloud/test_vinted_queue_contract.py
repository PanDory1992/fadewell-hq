from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from vinted_queue_contract import Queue


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / 'queue.sqlite')
        self.q = Queue(self.path)

    def tearDown(self):
        self.q.close()
        self.tmp.cleanup()

    def put(self, request='manual-1', cap='my_items', work='wardrobe'):
        return self.q.enqueue('account',cap,work,request,100)

    def test_manual_auto_storefront_coalesce_and_persist(self):
        job = self.put()
        self.assertEqual(self.put('auto-1'),job)
        self.assertEqual(self.put('storefront-1'),job)
        lease = self.q.claim('account',101)
        self.assertTrue(self.q.finish(lease,102,200,valid_complete_read=True))
        self.q.close()
        self.q = Queue(self.path)
        self.assertEqual(self.put('auto-1'),job)
        self.assertEqual(self.q.job(job)['state'],'done')
        self.assertNotEqual(self.put('auto-2'),job)

    def test_key_conflicts_and_writes_rejected(self):
        self.put()
        with self.assertRaises(ValueError):
            self.put(work='other')
        with self.assertRaises(PermissionError):
            self.put(cap='checkout_pay')

    def test_two_workers_only_one_lease(self):
        self.put()
        self.put('photo-1','get_transaction','photo-job')
        barrier = Barrier(2)
        def claim():
            q = Queue(self.path)
            try:
                barrier.wait(timeout=5)
                return q.claim('account',101)
            finally:
                q.close()
        with ThreadPoolExecutor(2) as pool:
            leases = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(sum(x is not None for x in leases),1)

    def test_403_blocks_other_consumers_and_persists(self):
        first = self.put()
        photo = self.put('photo-1','get_transaction','photo-job')
        lease = self.q.claim('account',101)
        self.assertTrue(self.q.finish(lease,102,403))
        self.q.close()
        self.q = Queue(self.path)
        self.assertIsNone(self.q.claim('account',1000000))
        self.assertEqual(self.q.health('account')['health'],'access_denied')
        self.assertEqual({self.q.job(first)['state'],self.q.job(photo)['state']},{'failed','queued'})
        self.assertFalse(self.q.finish(lease,103,200,valid_complete_read=True))

    def test_401_latches(self):
        self.put()
        self.q.finish(self.q.claim('account',101),102,401)
        self.assertIsNone(self.q.claim('account',100000))
        self.assertEqual(self.q.health('account')['health'],'auth_required')

    def test_429_wait_applies_to_entire_scope(self):
        self.put()
        self.q.finish(self.q.claim('account',101),102,429,retry_after=1800)
        self.put('photo-1','get_transaction','photo-job')
        self.assertIsNone(self.q.claim('account',1901))
        self.assertIsNotNone(self.q.claim('account',1902))

    def test_expired_worker_cannot_finish_or_publish(self):
        self.put()
        lease = self.q.claim('account',101,ttl=10)
        self.assertFalse(self.q.finish(lease,111,200,valid_complete_read=True))
        self.assertIsNone(self.q.claim('account',111))
        self.assertTrue(self.q.health('account')['blocked'])
        self.assertEqual(self.q.job(lease.id)['error'],'lease_expired')
        self.assertIsNone(self.q.claim('account',100000))

    def test_temporary_failure_cooldown_and_bounded_retries(self):
        job = self.put()
        t = 101
        for i in range(1,4):
            lease = self.q.claim('account',t)
            self.assertEqual(lease.attempt,i)
            self.q.finish(lease,t+1,503)
            self.assertIsNone(self.q.claim('account',t+2))
            t += 1+60*i
        self.assertEqual(self.q.job(job)['state'],'failed')
        self.assertIsNone(self.q.claim('account',t))

    def test_200_without_validation_not_healthy(self):
        job = self.put()
        self.q.finish(self.q.claim('account',101),102,200)
        self.assertEqual(self.q.job(job)['state'],'failed')
        self.assertIsNone(self.q.health('account')['last_success'])

    def test_status_not_leaking_fencing_token(self):
        job = self.put()
        self.q.claim('account',101)
        self.assertNotIn('token',self.q.job(job))


if __name__ == '__main__':
    unittest.main()
