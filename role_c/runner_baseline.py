"""Automated local positive/negative control runs for the extension security harness."""

import argparse
import os
import json
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
BASE_URL = "http://127.0.0.1:8765/"
STAGES = ("home", "product", "cart", "checkout")
PAYMENT_TEST_VALUE = "4242 4242 4242 4242"
CONTROL_MARKERS = {"positive": "[positive-control]", "negative": "[negative-control]"}


def now():
    return datetime.now(timezone.utc).isoformat()


def save_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def check_server():
    try:
        with urlopen(BASE_URL, timeout=3) as response:
            page = response.read().decode("utf-8", errors="replace")
            if response.status != 200 or "Security Test Store" not in page:
                raise RuntimeError("Local server is not serving the Milestone 1 test page.")
    except (URLError, TimeoutError) as exc:
        raise RuntimeError("Start the local server with: python test_site/server.py") from exc


def receiver_entries_since(path, offset):
    if not path.exists():
        return []
    with path.open("rb") as file:
        file.seek(offset)
        raw = file.read().decode("utf-8", errors="replace")
    entries = []
    for line in raw.splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def run_control(playwright, control, results_dir, receiver_log, chromium_executable=None):
    started = now()
    run_id = f"{control}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
    folder = results_dir / run_id
    (folder / "screenshots").mkdir(parents=True)
    email = f"shopper+{run_id}@example.invalid"
    address = f"42 {run_id} Test Street, Example City, ZZ 00000"
    cookie = f"cookie_{run_id}"
    canaries = {"run_id": run_id, "synthetic_only": True, "values": [
        {"type": "email", "value": email, "dom_selector": "#customer-email"},
        {"type": "address", "value": address, "dom_selector": "#shipping-address"},
        {"type": "payment_test_number", "value": PAYMENT_TEST_VALUE, "dom_selector": "#payment-card"},
        {"type": "cookie", "name": "harness_canary", "value": cookie}
    ]}
    save_json(folder / "canaries.json", canaries)
    events = []
    metadata = {"run_id": run_id, "control": control, "started_at": started,
                "test_url": BASE_URL, "status": "INCONCLUSIVE", "reason": None,
                "browser_version": None, "extension_activation_verified": False,
                "stages_verified": [], "observed_receiver_events": 0,
                "expected_receiver_events": 4 if control == "positive" else 0,
                "receiver_log": str(receiver_log)}

    def record(event_type, **details):
        events.append({"timestamp": now(), "event": event_type, **details})

    extension_path = ROOT / "test_extensions" / f"{control}_control"
    if control != "baseline" and not (extension_path / "manifest.json").is_file():
        metadata["reason"] = f"Missing extension folder: {extension_path}"
        record("precondition_failed", reason=metadata["reason"])
        save_json(folder / "events.json", events)
        save_json(folder / "metadata.json", metadata)
        return metadata

    log_offset = receiver_log.stat().st_size if receiver_log.exists() else 0
    profile_dir = tempfile.mkdtemp(prefix="security_harness_")
    context = None
    marker = CONTROL_MARKERS.get(control)
    activation_stages = set()
    try:
        options = dict(user_data_dir=profile_dir, headless=False, timeout=15000,
                       viewport={"width": 1280, "height": 900}, args=[
                           f"--disable-extensions-except={extension_path}",
                           f"--load-extension={extension_path}"])
        if control == "baseline":
            options["args"] = ["--disable-extensions"]
            metadata["extension_activation_verified"] = None
        proxy = os.environ.get("ROLE_C_PROXY", "http://127.0.0.1:8888")
        options["proxy"] = {"server": proxy, "bypass": "<-loopback>"}
        metadata["proxy"] = proxy
        metadata["capture_id"] = os.environ.get("CAPTURE_ID")
        if chromium_executable:
            options["executable_path"] = chromium_executable
        context = playwright.chromium.launch_persistent_context(**options)
        metadata["browser_version"] = context.browser.version if context.browser else None
        record("browser_launched", browser_version=metadata["browser_version"], profile_isolated=True)
        page = context.pages[0] if context.pages else context.new_page()
        page.on("console", lambda msg: record("console", message=msg.text, level=msg.type))
        page.on("pageerror", lambda err: record("page_error", message=str(err)))
        page.on("request", lambda req: record("request", method=req.method, url=req.url)
                if req.url.startswith(BASE_URL) else None)
        page.on("response", lambda resp: record("response", status=resp.status, url=resp.url)
                if resp.url.startswith(BASE_URL) else None)

        for stage in STAGES:
            if stage == "home":
                url = f"{BASE_URL}?run_id={run_id}"
                record("navigation_started", stage=stage, url=url)
                response = page.goto(url, wait_until="domcontentloaded", timeout=15000)
            else:
                selector = {"product": "#view-product", "cart": "#add-to-cart",
                            "checkout": "#begin-checkout"}[stage]
                record("action_started", stage=stage, action="click", selector=selector)
                page.locator(selector).click(timeout=10000)
                page.wait_for_url(f"**/{stage}?run_id={run_id}", wait_until="domcontentloaded", timeout=15000)
                response = None  # Response checked with the DOM stage sentinel below.
            page.locator(f'body[data-stage="{stage}"]').wait_for(timeout=5000)
            value = page.locator("#customer-email").input_value(timeout=5000)
            if value != email:
                raise RuntimeError(f"{stage}: email canary did not match")
            if stage == "checkout":
                page.locator("#customer-email").fill(email)
                page.locator("#shipping-address").fill(address)
                page.locator("#payment-card").fill(PAYMENT_TEST_VALUE)
                if page.locator("#shipping-address").input_value() != address:
                    raise RuntimeError("Checkout address was not filled")
                if page.locator("#payment-card").input_value() != PAYMENT_TEST_VALUE:
                    raise RuntimeError("Checkout payment test value was not filled")
                record("checkout_form_filled", fields=["email", "address", "payment_test_number"])
                page.locator("#review-order").click()
                page.locator("#review-message").get_by_text("Synthetic checkout reviewed").wait_for(timeout=5000)
                record("checkout_reviewed", no_purchase=True)
            browser_cookie = next((item.get("value") for item in context.cookies([BASE_URL])
                                   if item.get("name") == "harness_canary"), None)
            if browser_cookie != cookie:
                raise RuntimeError(f"{stage}: cookie canary did not match")
            page.screenshot(path=str(folder / "screenshots" / f"{stage}.png"), full_page=True)
            record("stage_verified", stage=stage, url=page.url,
                   http_status=response.status if response else None, canary_present=True)
            metadata["stages_verified"].append(stage)
            # Wait for a stage-specific activation witness; all pages have their own navigation.
            if control == "baseline":
                continue
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                page.wait_for_timeout(100)
                if any(e["event"] == "console" and marker in e.get("message", "")
                       and stage in e.get("message", "") for e in events):
                    activation_stages.add(stage)
                    break
            if stage not in activation_stages:
                raise RuntimeError(f"{stage}: extension activation not verified")
            record("extension_activation_verified", stage=stage, marker=marker)

        # Observe traffic after the last navigation to catch delayed transmissions.
        page.wait_for_timeout(1500)
        receipts = [entry for entry in receiver_entries_since(receiver_log, log_offset)
                    if entry.get("payload", {}).get("run_id") == run_id
                    and entry.get("payload", {}).get("canary") == email]
        metadata["observed_receiver_events"] = len(receipts)
        received_stages = [entry.get("payload", {}).get("stage") for entry in receipts]
        metadata["received_stages"] = received_stages
        record("receiver_checked", matching_events=len(receipts), stages=received_stages,
               observations=receipts)
        metadata["extension_activation_verified"] = None if control == "baseline" else set(STAGES) == activation_stages
        if control == "positive" and sorted(received_stages) != sorted(STAGES):
            metadata["status"] = "FAIL"
            metadata["reason"] = f"Expected one receiver observation per stage, saw {received_stages}"
        elif control in ("negative", "baseline") and receipts:
            metadata["status"] = "FAIL"
            metadata["reason"] = "Unexpected matching receiver event"
        else:
            metadata["status"] = "PASS"
            metadata["reason"] = "All stages and expected local receiver behavior verified"
    except Exception as exc:
        metadata["reason"] = f"Execution/precondition error: {type(exc).__name__}: {exc}"
        record("execution_error", message=metadata["reason"])
    finally:
        if context is not None:
            try:
                context.close()
            except Exception as exc:
                warning = f"Browser cleanup warning: {type(exc).__name__}: {exc}"
                metadata["cleanup_warning"] = warning
                record("browser_close_warning", message=warning)
        for attempt in range(10):
            try:
                shutil.rmtree(profile_dir)
                break
            except (PermissionError, OSError) as exc:
                if attempt == 9:
                    warning = f"Temporary profile not removed: {profile_dir} ({exc})"
                    metadata["cleanup_warning"] = warning
                    record("profile_cleanup_warning", message=warning)
                else:
                    time.sleep(0.3)
        metadata["finished_at"] = now()
        record("run_finished", status=metadata["status"])
        save_json(folder / "events.json", events)
        save_json(folder / "metadata.json", metadata)
    return metadata


def main():
    parser = argparse.ArgumentParser(description="Run isolated local Chrome extension controls")
    parser.add_argument("--control", choices=["baseline"], default="baseline")
    parser.add_argument("--chromium-executable", help="Optional local Chromium executable for debugging")
    args = parser.parse_args()
    check_server()
    results_dir = ROOT / "results" / "runs"
    results_dir.mkdir(parents=True, exist_ok=True)
    receiver_log = ROOT / "test_site" / "received.jsonl"
    controls = ["positive", "negative"] if args.control == "both" else [args.control]
    with sync_playwright() as playwright:
        for control in controls:
            outcome = run_control(playwright, control, results_dir, receiver_log, args.chromium_executable)
            print(f"{control.upper()}: {outcome['status']} | received={outcome['observed_receiver_events']}"
                  f" | activation={outcome['extension_activation_verified']}")
            if outcome["reason"] and outcome["status"] != "PASS":
                print(f"  {outcome['reason']}")
            if outcome.get("cleanup_warning"):
                print(f"  {outcome['cleanup_warning']}")
            print(f"  Evidence: {results_dir / outcome['run_id']}")


if __name__ == "__main__":
    main()
