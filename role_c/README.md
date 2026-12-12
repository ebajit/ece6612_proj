# Role C — Network measurement and payload analysis

Windows / Python 3.13 research workflow for the ECE 6612 shopping-extension study. The source scripts are preserved from the experiment. `results_summary.csv` contains aggregate measurements regenerated from the archived pilot summaries and request headers; raw capture hashes were checked. Keepa and Camelizer are supplementary, not part of the five-extension paper cohort. Raw captures, browser profiles, commercial extension packages and private keys are intentionally excluded; retain original evidence privately for authorized review.

## Setup (PowerShell, from role_c)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r requirements-browser.txt
python -m playwright install chromium
python -m unittest test_analyze
python setup_tls_fixed.py
python -c "import certifi; from pathlib import Path; Path('tls_lab/combined_ca.pem').write_bytes(Path(certifi.where()).read_bytes()+b'\n'+Path('tls_lab/upstream_ca.pem').read_bytes())"
mitmdump --listen-host 127.0.0.1 --listen-port 8888 --set confdir=tls_lab/proxy
```
Stop mitmdump with Ctrl+C after it generates its local CA. Obtain the extension snapshots independently and place unpacked packages under `commercial_extensions/<slug>/`; copy `extension_inventory.csv` to `commercial_extensions/inventory.csv` and update versions if necessary. Exact historical releases may not be available. Do not use a signed-in browser profile or real customer data.

In a separate activated terminal run `python https_server.py`. In the original terminal run `./run_all_extensions.ps1`. The batch temporarily trusts the generated proxy CA in the current Windows user certificate store and attempts to remove it in a finally block. Verify removal after the experiment; do not use this CA for ordinary browsing. The batch includes baseline and seven extension runs. It requires port 8888 to be free. Generated outputs stay local.

## Interpretation

One fresh-profile HTTPS pilot per condition, 30-second idle period followed by four storefront stages. Request counts include browser and onboarding traffic; matching extension Origin is limited attribution evidence. CDP witnesses do not prove DOM reads or feature activation. Canary non-detection is limited to tested representations and conditions. The original analyzer does not implement the separate offline hash recheck described in the paper. The aggregate summary is not a substitute for raw evidence.

Setup instructions have not been end-to-end retested in this packaging environment.
