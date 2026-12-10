# rules.py - everything the scanner looks for 
# Edit this file to add or remove checks

# Each rule is:  "rule_name": ("category", r"regex")
# Categories:
#   network_sink - places data can leave the extension
#   data_source  - places user data is read
#   dynamic_code - code that runs or loads other code
#   obfuscation  - signs the code is hidden or encoded
RULES = {
    # network sinks
    "fetch": ("network_sink", r"\bfetch\s*\("),
    "xhr": ("network_sink", r"\bXMLHttpRequest\b"),
    "send_beacon": ("network_sink", r"\bsendBeacon\s*\("),
    "websocket": ("network_sink", r"\bnew\s+WebSocket\s*\("),
    "runtime_message": (
        "network_sink",
        r"\bchrome\.runtime\.sendMessage\b",
    ),  # content script -> background
    # data sources
    "document_cookie": ("data_source", r"\bdocument\.cookie\b"),
    "chrome_cookies": ("data_source", r"\bchrome\.cookies\.\w+"),
    "chrome_history": ("data_source", r"\bchrome\.history\.\w+"),
    "chrome_tabs": ("data_source", r"\bchrome\.tabs\.(query|get|onUpdated)\b"),
    "form_selector": (
        "data_source",
        r"querySelector(All)?\(\s*['\"][^'\"]*(input|form|textarea|select)",
    ),
    "form_data": ("data_source", r"\bnew\s+FormData\s*\("),
    "input_listener": (
        "data_source",
        r"addEventListener\(\s*['\"](input|change|keyup|submit)['\"]",
    ),
    "page_url": ("data_source", r"\b(location\.href|document\.referrer)\b"),
    # dynamic code
    "eval": ("dynamic_code", r"\beval\s*\("),
    "new_function": ("dynamic_code", r"\bnew\s+Function\s*\("),
    "execute_script": ("dynamic_code", r"\bchrome\.scripting\.executeScript\b"),
    # obfuscation
    "atob_btoa": ("obfuscation", r"\b(atob|btoa)\s*\("),
    "from_char_code": ("obfuscation", r"String\.fromCharCode\s*\("),
    "packer": ("obfuscation", r"eval\(function\(p,a,c,k,e,[rd]\)"),
    "hex_escapes": ("obfuscation", r"(\\x[0-9a-fA-F]{2}){8,}"),
    "obfuscator_names": ("obfuscation", r"\b_0x[0-9a-f]{4,6}\b"),
    "base64_blob": ("obfuscation", r"['\"][A-Za-z0-9+/]{100,}={0,2}['\"]"),
}

# Regex for full URLs like https://api.example.com/path
# URL_REGEX = r"(?:https?|wss?)://[A-Za-z0-9.-]+"
# Group 1 is the host: "(?:[^\s/@'\"]+@)?" skips a "key@" part, as in Sentry URLs
URL_REGEX = r"(?:https?|wss?)://(?:[^\s/@'\"]+@)?([A-Za-z0-9.-]+)"

# Third-party services, if any of these strings appear in the code, we report the SDK
SDKS = {
    "Google Analytics": ["google-analytics.com", "googletagmanager.com"],
    "Segment": ["api.segment.io", "cdn.segment.com"],
    "Mixpanel": ["api.mixpanel.com"],
    "Amplitude": ["api.amplitude.com", "api2.amplitude.com"],
    "Sentry": ["sentry.io"],
    "Hotjar": ["hotjar.com"],
    "FullStory": ["fullstory.com"],
    "Microsoft Clarity": ["clarity.ms"],
    "CJ Affiliate": [
        "anrdoezrs.net",
        "jdoqocy.com",
        "tkqlhce.com",
        "dpbolvw.net",
        "kqzyfj.com",
    ],
    "Rakuten LinkShare": ["linksynergy.com"],
    "Impact": ["impact.com", "sjv.io", "pxf.io"],
    "Awin": ["awin1.com"],
    "ShareASale": ["shareasale.com"],
}

# Domains that appear in almost every bundle (specs, docs, licenses) that are not particularly interesting
NOISE_DOMAINS = {
    "w3.org",
    "schema.org",
    "example.com",
    "github.com",
    "mozilla.org",
    "reactjs.org",
    "react.dev",
    "fb.me",
    "npmjs.com",
    "localhost",
    "jquery.com",
    "jquery.org",
    "lodash.com",
    "underscorejs.org",
    "feross.org",
    "mths.be",
    "npms.io",
    "openjsf.org",
    "js.org",
    "github.io",
    "goo.gl",
    "bit.ly",
    "regex101.com",
    "regexr.com",
    "strictly-software.com",
    "w3ctech.com",
    "evilmartians.com",
    "chriskempson.com",
    "ethanschoonover.com",
    "monokai.nl",
    "railscasts.com",
    "sethawright.com",
    "tybenz.com",
    "hart-dev.com",
    "clrs.cc",
}

# Only report this many matches per rule per file (minified bundles can have thousands)
# The total count is still recorded.
MAX_MATCHES_PER_RULE = 20
