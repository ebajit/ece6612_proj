import json, uuid, urllib.request
from pathlib import Path
run='smoke_'+uuid.uuid4().hex
value=f'shopper+{run}@example.invalid'
Path('smoke_canaries.json').write_text(json.dumps({'run_id':run,'synthetic_only':True,'values':{'email':{'value':value,'run_unique':True}}},indent=2))
# Explicit ProxyHandler bypasses neither environment nor localhost reliably on all OSes;
# use an absolute-form HTTP request directly to the proxy instead.
import http.client
c=http.client.HTTPConnection('127.0.0.1',8888,timeout=10)
c.request('POST','http://127.0.0.1:8765/collect',json.dumps({'canary':value}),{'Content-Type':'application/json','Host':'127.0.0.1:8765'})
r=c.getresponse(); print('Receiver status:',r.status); r.read(); c.close()
assert r.status==204
