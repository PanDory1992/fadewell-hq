import unittest
from datetime import datetime, timezone

from vinted_wardrobe_worker import run_wardrobe
from vinted_read_adapter import Reply

JOB='12345678-1234-1234-1234-123456789abc'
TOKEN='87654321-4321-4321-4321-cba987654321'


def page(id, pages=2, count=2):
    return Reply(200,{'items':[{'id':id,'user_id':42,'price':{'amount':'99.99','currency_code':'PLN'},
        'is_closed':False,'is_draft':False,'is_hidden':False,'is_reserved':False,'is_processing':False}],
        'pagination':{'total_pages':pages,'total_entries':count}})


class Harness:
    def __init__(self, replies, permits=(True,True), stage=True):
        self.replies=list(replies);self.permits=list(permits);self.stage=stage;self.calls=[]
    def rpc(self,name,params):
        self.calls.append((name,params))
        if name=='hq_vg2_claim':
            assert params['p_capability']=='my_items'
            return {'id':JOB,'token':TOKEN,'scope':'scope','capability':'my_items'}
        if name=='hq_vg2_permit_read': return self.permits.pop(0)
        if name=='hq_vg2_finish': return True
        if name=='hq_vg2_stage_wardrobe':
            if self.stage is None: raise TimeoutError('ambiguous outcome')
            return self.stage
        raise AssertionError(name)
    def page(self,seller_id,number):
        self.calls.append(('page',number))
        return self.replies.pop(0)
    def run(self,enabled=True):
        return run_wardrobe(self.rpc,self,'scope',42,enabled=enabled,clock=lambda:datetime(2026,12,21,tzinfo=timezone.utc))


class WorkerTests(unittest.TestCase):
    def test_default_off(self):
        h=Harness([]);self.assertEqual(h.run(False).state,'disabled');self.assertEqual(h.calls,[])
    def test_complete_ordered_fenced_stage(self):
        h=Harness([page(1),page(2)]);self.assertEqual(h.run().count,2)
        self.assertEqual([x[0] for x in h.calls],['hq_vg2_claim','hq_vg2_permit_read','page','hq_vg2_permit_read','page','hq_vg2_stage_wardrobe'])
        self.assertEqual(h.calls[-1][1]['p_items'][0]['price'],'99.99')
    def test_denial_on_second_page(self):
        h=Harness([page(1),Reply(403,'denied')]);self.assertEqual(h.run().state,'failed')
        self.assertEqual(h.calls[-1][1]['p_http_status'],403)
        self.assertNotIn('hq_vg2_stage_wardrobe',[x[0] for x in h.calls])
    def test_gate_lost_before_second_page(self):
        h=Harness([page(1),page(2)],permits=(True,False));self.assertEqual(h.run().state,'fence_lost')
        self.assertEqual(sum(name=='page' for name,_ in h.calls),1)
    def test_ambiguous_stage_never_retried(self):
        h=Harness([page(1),page(2)],stage=None);self.assertEqual(h.run().state,'staging_unknown')
        self.assertEqual(sum(name=='hq_vg2_stage_wardrobe' for name,_ in h.calls),1)
    def test_invalid_page_not_staged(self):
        h=Harness([Reply(200,{'items':[]})]);self.assertEqual(h.run().state,'failed')
        self.assertEqual(h.calls[-1][1]['p_valid_complete_read'],False)
    def test_stale_staging_not_success(self):
        h=Harness([page(1),page(2)],stage=False);self.assertEqual(h.run().state,'fence_lost')


if __name__=='__main__': unittest.main()
