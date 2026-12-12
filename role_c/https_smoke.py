import http.client, ssl, json, uuid
from pathlib import Path
run='https_smoke_'+uuid.uuid4().hex
value=f'shopper+{run}@example.invalid'
Path('https_smoke_canaries.json').write_text(json.dumps({'run_id':run,'synthetic_only':True,'values':{'email':{'value':value,'run_unique':True}}},indent=2),encoding='utf-8')
ctx=ssl.create_default_context(cafile='tls_lab/proxy/mitmproxy-ca-cert.pem')
c=http.client.HTTPSConnection('127.0.0.1',8888,context=ctx,timeout=15)
c.set_tunnel('127.0.0.1',8443)
try:
    c.connect()
    print('TLS version:',c.sock.version())
    c.request('POST','/collect',json.dumps({'canary':value,'run_id':run}),{'Content-Type':'application/json','Host':'127.0.0.1:8443'})
    r=c.getresponse(); print('Receiver status:',r.status); r.read()
    if r.status!=204: raise RuntimeError('Expected HTTP 204')
finally: c.close()
