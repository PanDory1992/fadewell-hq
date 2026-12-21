"""All 60 pinned upstream input signatures -> checked offline JSON contract.

No eval/import of upstream, no invocation, no caller-supplied Context. Type
validation is not business authorization or proof an operation is implemented.
"""
import ast
import json
import math
from pathlib import Path
from vinted_gateway_v2 import CAPABILITIES,UPSTREAM_REVISION

ENUMS={
 'Order':['relevance','newest_first','price_low_to_high','price_high_to_low'],
 'Condition':['new_with_tags','new_without_tags','very_good','good','satisfactory'],
 'OrderStatus':['all','in_progress','completed','canceled'],
 'Shipping':['auto','home','pickup'],
}

def _type(node):
    if isinstance(node,ast.Name):
        n=node.id
        if n in ENUMS:return {'type':'string','enum':ENUMS[n]}
        if n=='str':return {'type':'string','maxLength':10000}
        if n=='int':return {'type':'integer'}
        if n=='float':return {'type':'number'}
        if n=='bool':return {'type':'boolean'}
    if isinstance(node,ast.Subscript) and isinstance(node.value,ast.Name):
        n=node.value.id
        if n=='Optional':return {'anyOf':[_type(node.slice),{'type':'null'}]}
        if n=='list':return {'type':'array','items':_type(node.slice),'maxItems':100}
        if n=='dict' and isinstance(node.slice,ast.Tuple) and len(node.slice.elts)==2:
            key,value=node.slice.elts
            if not isinstance(key,ast.Name) or key.id not in ('str','int'):raise ValueError('unsupported dict key')
            return {'type':'object','additionalProperties':_type(value),'maxProperties':100,
                    'propertyNames':{'type':'string','maxLength':128,**({'pattern':'^[0-9]+$'} if key.id=='int' else {})}}
    raise ValueError('unsupported pinned signature annotation')

def schemas(manifest=None):
    if manifest is None:manifest=json.loads(Path(__file__).with_name('vinted_capabilities.json').read_text(encoding='utf-8'))
    if manifest['upstream_revision']!=UPSTREAM_REVISION:raise ValueError('unverified upstream revision')
    result={}
    for row in manifest['capabilities']:
        name=row['name']
        if name in result or name not in CAPABILITIES:raise ValueError('unexpected capability')
        parsed=ast.parse('def f('+row['signature']+'):\n    pass')
        if len(parsed.body)!=1 or not isinstance(parsed.body[0],ast.FunctionDef):raise ValueError('unsafe signature')
        a=parsed.body[0].args
        if a.posonlyargs or a.kwonlyargs or a.vararg or a.kwarg:raise ValueError('unsupported signature')
        defaults=[None]*(len(a.args)-len(a.defaults))+list(a.defaults)
        props={}; required=[]
        for arg,default in zip(a.args,defaults):
            if isinstance(arg.annotation,ast.Name) and arg.annotation.id=='Context':
                if name!='checkout_pay' or arg.arg!='ctx':raise ValueError('unexpected server-only parameter')
                continue
            schema=_type(arg.annotation)
            if default is None:required.append(arg.arg)
            else:schema={**schema,'default':ast.literal_eval(default)}
            props[arg.arg]=schema
        result[name]={'type':'object','properties':props,'required':required,'additionalProperties':False}
    if set(result)!=set(CAPABILITIES):raise ValueError('incomplete manifest')
    return result

def _matches(s,v):
    if 'anyOf' in s:return any(_matches(x,v) for x in s['anyOf'])
    t=s['type']
    if t=='null':return v is None
    if t=='string':return isinstance(v,str) and len(v)<=s.get('maxLength',10000) and ('enum' not in s or v in s['enum'])
    if t=='integer':return type(v) is int
    if t=='number':return type(v) in (int,float) and math.isfinite(v)
    if t=='boolean':return type(v) is bool
    if t=='array':return isinstance(v,list) and len(v)<=s['maxItems'] and all(_matches(s['items'],x) for x in v)
    if t=='object':
        if not isinstance(v,dict) or len(v)>s.get('maxProperties',100):return False
        if 'properties' in s:return set(s['required'])<=v.keys()<=s['properties'].keys() and all(_matches(s['properties'][k],x) for k,x in v.items())
        key=s['propertyNames'];return all(isinstance(k,str) and len(k)<=key['maxLength'] and ('pattern' not in key or (k.isascii() and k.isdigit())) and _matches(s['additionalProperties'],x) for k,x in v.items())
    return False

def validate_preview(name,payload,*,owner_verified=False):
    if owner_verified is not True:raise PermissionError('owner authorization required')
    schema=schemas()[name]
    if not _matches(schema,payload):raise ValueError('invalid capability input')
    return {'capability':name,'mode':'SANDBOX_PREVIEW_ONLY','validated':True,'executed':False,'external_side_effects':False}
