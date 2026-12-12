"""mitmproxy addon: private HTTP flow evidence, one record per completed/failed flow."""
import os, json, base64
from datetime import datetime, timezone
from pathlib import Path

def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()

def record(flow):
    r = flow.request
    try:
        body = r.get_content(strict=True)
        error = None if body is not None else 'body unavailable'
    except ValueError:
        body, error = r.raw_content, 'content decoding failed; raw bytes retained'
    row = dict(capture_id=os.environ['CAPTURE_ID'], timestamp_utc=utc(r.timestamp_start),
               host=r.pretty_host, url=r.pretty_url, method=r.method,
               headers=list(r.headers.items(multi=True)),
               body_b64=None if body is None else base64.b64encode(body).decode(),
               status=flow.response.status_code if flow.response else None,
               source='mitmproxy', initiator=None,
               error=error, flow_error=str(flow.error) if flow.error else None)
    with Path(os.environ['CAPTURE_FILE']).open('a', encoding='utf-8') as f:
        f.write(json.dumps(row)+'\n')

response = record
error = record
