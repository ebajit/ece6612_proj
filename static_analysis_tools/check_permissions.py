# check_permissions.py - compare the permissions an extension requests with the APIs its code uses.
#
# Usage (run from the repo root):
#   python check_permissions.py <unpacked_folder> <name>
#
# Adds this extension's rows to ./permissions.csv (replacing any old rows for it).
# Verdicts:
#   used    - the code calls the matching API at least once
#   unused  - no calls found, and no signs of indirect access to `chrome`
#   unclear - no direct calls, but the code accesses `chrome` indirectly, so it might still be used
#   manual  - can't be decided by searching; check by hand (see the note column)
#   n/a     - the permission has no API to look for

import csv
import json
import re
import sys
from pathlib import Path

# Permissions whose API name differs from the permission name, or that have no API
# permission -> (regex to search for, or None, note for the CSV)
SPECIAL = {
    "activeTab": (r"\b(chrome|browser)\.(action\.onClicked|scripting\.executeScript)\b",
                  "counts icon-click handlers and executeScript calls"),
    "tabs": (None, "chrome.tabs works without this permission; check whether code reads tab.url or tab.title"),
    "unlimitedStorage": (None, "no API; only raises the storage quota"),
}

# Permissions whose API has a different name
API_NAME = {
    "declarativeNetRequestWithHostAccess": "declarativeNetRequest",
    "declarativeNetRequestFeedback": "declarativeNetRequest",
    "webRequestBlocking": "webRequest",
}

# Ways code can reach the chrome API without writing chrome.X
INDIRECT_ACCESS = [
    r"\bchrome\[['\"][a-zA-Z]+['\"]\]",     # chrome["cookies"]
    r"=\s*chrome\s*[,;]",                   # var c = chrome;
    r"\(\s*(self\.|window\.|globalThis\.)?chrome\s*\)",   # (function(t){...})(chrome)
]


def read_code(ext_dir):
    # All JS and HTML in one string; skip Chrome's signature folder
    parts = []
    for path in Path(ext_dir).rglob("*"):
        if path.suffix in (".js", ".html") and "_metadata" not in path.parts:
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def check(permission, code, has_indirect):
    if permission in SPECIAL:
        pattern, note = SPECIAL[permission]
        if pattern is None:
            return 0, ("n/a" if "no API" in note else "manual"), note
        refs = len(re.findall(pattern, code))
        if refs > 0:
            return refs, "used", note
        return 0, ("unclear" if has_indirect else "unused"), note

    api = re.escape(API_NAME.get(permission, permission))

    # 1. Direct calls: chrome.webRequest.onBeforeRequest
    direct = len(re.findall(r"\b(chrome|browser)\." + api + r"\.", code))
    if direct > 0:
        return direct, "used", ""

    # 2. Calls through a variable: t.webRequest.onBeforeRequest (bundlers often do `t = chrome`)
    via_alias = len(re.findall(r"\b[A-Za-z_$][\w$]*\." + api + r"\.[A-Za-z]", code))
    if via_alias > 0:
        return via_alias, "used", "only through a variable (e.g. t.X.method); spot-check by hand"

    # 3. No calls found at all
    if has_indirect:
        return 0, "unclear", "code accesses chrome indirectly"
    return 0, "unused", ""


def main(ext_dir, name):
    manifest = json.loads((Path(ext_dir) / "manifest.json").read_text(encoding="utf-8-sig"))
    code = read_code(ext_dir)
    has_indirect = any(re.search(p, code) for p in INDIRECT_ACCESS)

    rows = []
    for kind in ("permissions", "optional_permissions"):
        for permission in manifest.get(kind, []):
            if "://" in permission or permission == "<all_urls>":
                continue                    # host patterns (MV2 style) are not API permissions
            refs, verdict, note = check(permission, code, has_indirect)
            rows.append({"Extension": name, "Permission": permission,
                         "Kind": "required" if kind == "permissions" else "optional",
                         "Code Refs": refs, "Verdict": verdict, "Note": note})

    # Print a quick summary
    for r in rows:
        print(f"  {r['Permission']:<40} {r['Kind']:<9} refs={r['Code Refs']:<5} {r['Verdict']}")
    unused = [r["Permission"] for r in rows if r["Verdict"] == "unused" and r["Kind"] == "required"]
    print(f"{name}: {'OVERPRIVILEGED - unused: ' + ', '.join(unused) if unused else 'no unused required permissions'}")

    # Update ./permissions.csv: drop old rows for this extension, add the new ones
    csv_path = Path("permissions.csv")
    columns = ["Extension", "Permission", "Kind", "Code Refs", "Verdict", "Note"]
    old = []
    if csv_path.exists():
        with open(csv_path, newline="") as f:
            old = [r for r in csv.DictReader(f) if r["Extension"] != name]
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(old + rows)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python check_permissions.py <unpacked_folder> <name>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])
