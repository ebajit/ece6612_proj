import ssl
from pathlib import Path
from http.server import ThreadingHTTPServer
from test_site import server
root=Path(__file__).resolve().parent
server.LOG=root/'tls_lab'/'received_https.jsonl'
ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(root/'tls_lab'/'server_cert.pem',root/'tls_lab'/'server_key.pem')
httpd=ThreadingHTTPServer(('127.0.0.1',8443),server.Handler)
httpd.socket=ctx.wrap_socket(httpd.socket,server_side=True)
print('Open https://127.0.0.1:8443',flush=True)
httpd.serve_forever()
