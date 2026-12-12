# Role B — Browser runtime and lifecycle measurements

Python/Playwright/Chromium harness for the synthetic, local **HTTP** storefront (`http://127.0.0.1:8765/`). This is the Role B environment, separate from Role C's HTTPS/mitmproxy pilot. Do not merge request counts between the experiments.

## Setup (PowerShell)

```powershell
cd role_b
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
```

Start the synthetic site in one terminal:

```powershell
python test_site/server.py
```

In a second terminal, run the pure-Python tests:

```powershell
python -m unittest discover -p "test_*.py"
```

Inspect options for an experiment before running it, for example `python batch_activation.py --help`, `python scope_probe.py --help`, or `python repeated_lifecycle.py --help`. To locate local unpacked extensions, use `python inventory.py --help` and the Chrome profile option relevant to your machine. Historical third-party extension snapshots and browser profiles are **not distributed** in this repository; paths and versions need to be supplied for a new run.

## Interpretation

- CDP execution-context witnesses establish that a matching extension-associated execution world was observed in a page frame; they do not establish DOM reads or sensitive-data transmission.
- Browser-session network request counts include browser and automatically opened external webpage traffic. Frame associations alone do not prove which code initiated a request.
- The 25 activation trials and lifecycle statistics discussed in the paper were generated separately; original raw evidence remains outside Git. The scripts can reproduce the *method*, not the exact historical results without identical browser, extensions, and environment.
- Only synthetic test data is appropriate. Never run untrusted extensions in a profile signed into real accounts; an isolated profile is not a complete security sandbox.

## Contents

`test_site/` is the local synthetic storefront. `test_extensions/` contains small positive and negative control extensions also present in Role C. `batch_activation.py`, `scope_probe.py`, `repeated_lifecycle.py`, and `traffic_origin_review.py` cover the principal execution and lifecycle measurements; other scripts implement earlier experiments and evidence correlation. Test modules are retained for verification.
