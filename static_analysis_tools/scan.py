# scan.py - minimal static scanner for Chrome extensions

USAGE = """Usage:
  python scan.py download <extension_id> <output.crx>
  python scan.py unpack   <file.crx> <output_folder>
  python scan.py scan     <unpacked_folder> <name> <output_folder>"""

import csv
import io
import json
import re
import struct
import sys
import urllib.request
import zipfile
from pathlib import Path

from rules import MAX_MATCHES_PER_RULE, NOISE_DOMAINS, RULES, SDKS, URL_REGEX

# ---------------------------------------------------------------- download / unpack


def download(ext_id, out_path):
    # Chrome's own update server returns the .crx for any public extension ID
    url = (
        "https://clients2.google.com/service/update2/crx?response=redirect"
        "&prodversion=131.0&acceptformat=crx3&x=id%3D" + ext_id + "%26uc"
    )
    data = urllib.request.urlopen(url).read()
    Path(out_path).write_bytes(data)
    print(f"saved {len(data)} bytes to {out_path}")


def unpack(crx_path, out_dir):
    # A CRX3 file is: "Cr24" (4 bytes) + version (4 bytes) + header length (4 bytes)
    # + header + a normal zip file. We skip past the header and unzip the rest
    data = Path(crx_path).read_bytes()
    if data[:4] == b"Cr24":
        header_len = struct.unpack("<I", data[8:12])[0]  # little-endian uint32
        zip_start = 12 + header_len
    else:
        zip_start = 0  # already a plain zip
    # extractall() refuses paths with ".." or a leading "/", so a malicious zip can't escape out_dir
    with zipfile.ZipFile(io.BytesIO(data[zip_start:])) as z:
        z.extractall(out_dir)
    print(f"unpacked to {out_dir}")


# ---------------------------------------------------------------- manifest

def read_manifest(ext_dir):
    manifest = json.loads(
        (Path(ext_dir) / "manifest.json").read_text(encoding="utf-8-sig")
    )

    # Collect every URL pattern content scripts are injected into
    content_matches = []
    for cs in manifest.get("content_scripts", []):
        content_matches += cs.get("matches", [])

    return {
        "name": manifest.get("name"),
        "version": manifest.get("version"),
        "manifest_version": manifest.get("manifest_version"),
        "permissions": manifest.get("permissions", []),
        "optional_permissions": manifest.get("optional_permissions", []),
        "host_permissions": manifest.get("host_permissions", []),
        "content_script_matches": sorted(set(content_matches)),
        "service_worker": manifest.get("background", {}).get("service_worker"),
        "web_accessible_resources": manifest.get("web_accessible_resources", []),
        "externally_connectable": manifest.get("externally_connectable"),
    }


# ---------------------------------------------------------------- code scanning


def line_and_col(text, offset):
    # Line = number of newlines before the match, plus 1
    # Col  = distance from the last newline before the match
    line = text.count("\n", 0, offset) + 1
    col = offset - text.rfind("\n", 0, offset)
    return line, col


def scan_file(text, rel_path):
    findings = []
    counts = {}
    for rule_name, (category, pattern) in RULES.items():
        matches = list(re.finditer(pattern, text))
        if not matches:
            continue
        counts[rule_name] = len(matches)
        for m in matches[:MAX_MATCHES_PER_RULE]:
            line, col = line_and_col(text, m.start())
            findings.append(
                {
                    "rule": rule_name,
                    "category": category,
                    "file": rel_path,
                    "line": line,
                    "col": col,
                    "offset": m.start(),  # exact position, used later by the LLM validator
                    "match": m.group(0)[:100],
                    "context": text[max(0, m.start() - 100) : m.end() + 100],
                }
            )
    return findings, counts


# def base_domain(host):
# "api.honey.io" -> "honey.io". Good enough for grouping; wrong for things like "x.co.uk"
# parts = host.lower().split(".")
# return ".".join(parts[-2:])


def base_domain(host):
    parts = host.lower().split(".")
    # "www.amazon.co.uk" -> "amazon.co.uk", since "co.uk" is not a real domain
    if (
        len(parts) >= 3
        and len(parts[-1]) == 2
        and parts[-2] in ("co", "com", "net", "org", "ac", "gov")
    ):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def scan_extension(ext_dir):
    ext_dir = Path(ext_dir)
    all_findings = []
    rule_counts = {}          # rule -> total matches across all files
    domains = {}              # base domain -> set of files it appears in
    sdks = {}                 # sdk name -> set of files it appears in
    js_files = 0              # how many .js files we scanned
    minified = []             # .js files that look minified

    for path in sorted(ext_dir.rglob("*")):
        if path.suffix not in (".js", ".html", ".json") or "_metadata" in path.parts:
            continue
        rel = path.relative_to(ext_dir).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")

        # minified code has very long lines (thousands of chars); normal code is generally under ~100
        if path.suffix == ".js":
            js_files += 1
            lines = text.split("\n")
            avg_len = sum(len(line) for line in lines) / len(lines)
            if avg_len > 300:
                minified.append(rel)

        findings, counts = scan_file(text, rel)
        all_findings += findings
        for rule, n in counts.items():
            rule_counts[rule] = rule_counts.get(rule, 0) + n

        for host in re.findall(URL_REGEX, text):
            if host.endswith("."):          # half a URL, built by string concatenation
                continue
            domains.setdefault(base_domain(host), set()).add(rel)

        for sdk, patterns in SDKS.items():
            if any(p in text for p in patterns):
                sdks.setdefault(sdk, set()).add(rel)

    return {
        "findings": all_findings,
        "rule_counts": rule_counts,
        "domains": {d: sorted(f) for d, f in sorted(domains.items()) if d not in NOISE_DOMAINS},
        "sdks": {s: sorted(f) for s, f in sorted(sdks.items())},
        "js_files": js_files,              
        "minified_files": minified,         
    }


# ---------------------------------------------------------------- output
def write_outputs(name, manifest, scan, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Full detail for this extension
    full = {"extension": name, "manifest": manifest, **scan}
    (out_dir / "findings.json").write_text(json.dumps(full, indent=2))

    # 2. One summary row in a CSV shared by all 8 extensions (Role C merges it into results.csv)
    row = {
        "Extension": name,
        "Version": manifest["version"],
        "Manifest Version": manifest["manifest_version"],
        "Manifest Permissions": " | ".join(manifest["permissions"]),
        "Host Permissions": " | ".join(manifest["host_permissions"]),
        "Content Script Matches": " | ".join(manifest["content_script_matches"]),
        "Hardcoded Domains": " | ".join(scan["domains"]),
        "SDKs": " | ".join(scan["sdks"]),
        "Minified Files": f"{len(scan['minified_files'])} of {scan['js_files']}",
        "Rule Counts": " | ".join(
            f"{r}={n}" for r, n in sorted(scan["rule_counts"].items())
        ),
    }
    csv_path = Path("static_results.csv")  # in the folder you run the script from
    rows = []
    if csv_path.exists():
        with open(csv_path, newline="") as f:
            rows = [
                r for r in csv.DictReader(f) if r["Extension"] != name
            ]  # drop old row for this ext
    rows.append(row)
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader()
        writer.writerows(rows)

    print(
        f"{name}: {len(scan['findings'])} findings, {len(scan['domains'])} domains, "
        f"{len(scan['sdks'])} SDKs -> {out_dir / 'findings.json'}"
    )


# ---------------------------------------------------------------- command line

if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "download":
        download(sys.argv[2], sys.argv[3])
    elif command == "unpack":
        unpack(sys.argv[2], sys.argv[3])
    elif command == "scan":
        ext_dir, name, out_dir = sys.argv[2], sys.argv[3], sys.argv[4]
        manifest = read_manifest(ext_dir)
        write_outputs(name, manifest, scan_extension(ext_dir), out_dir)
    else:
        print(USAGE)
