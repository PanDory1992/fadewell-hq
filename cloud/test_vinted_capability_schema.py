import unittest
from vinted_capability_schema import schemas,validate_preview

def sample(s):
    if 'anyOf' in s:return sample(s['anyOf'][0])
    if 'enum' in s:return s['enum'][0]
    return {'string':'fixture','integer':1,'number':1.5,'boolean':True,'array':[],'object':{},'null':None}[s['type']]

class CapabilitySchemas(unittest.TestCase):
    def test_all_60_required_inputs_validate_offline(self):
        catalog=schemas();self.assertEqual(len(catalog),60)
        for name,s in catalog.items():
            with self.subTest(name=name):
                p={k:sample(s['properties'][k]) for k in s['required']}
                self.assertFalse(validate_preview(name,p,owner_verified=True)['executed'])
                with self.assertRaises(ValueError):validate_preview(name,{**p,'unexpected':1},owner_verified=True)
    def test_server_context_not_exposed(self):
        self.assertNotIn('ctx',schemas()['checkout_pay']['properties'])
    def test_wrong_enum_missing_id_and_bool_as_int(self):
        for name,p in [('search',{'order':'bad'}),('get_item',{}),('get_transaction',{'transaction_id':True})]:
            with self.subTest(name=name),self.assertRaises(ValueError):validate_preview(name,p,owner_verified=True)
    def test_owner_gate(self):
        with self.assertRaises(PermissionError):validate_preview('my_items',{})
    def test_numeric_dict_keys(self):
        self.assertTrue(validate_preview('set_bundle_discounts',{'enabled':True,'tiers':{'2':10}},owner_verified=True)['validated'])
        with self.assertRaises(ValueError):validate_preview('set_bundle_discounts',{'enabled':True,'tiers':{'x':10}},owner_verified=True)

if __name__=='__main__':unittest.main()
