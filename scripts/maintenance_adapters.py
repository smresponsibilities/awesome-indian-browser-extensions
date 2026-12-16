"""Read-only adapters for explicit, official package/store/manifest source URLs."""
import re
from maintenance_extension_stores import store_adapter
from urllib.parse import quote, urlsplit, unquote

NAME = r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}"


def adapter(url):
    store = store_adapter(url)
    if store:
        return store
    try:
        p = urlsplit(url)
        if p.scheme != "https" or p.netloc != p.hostname or p.query or p.fragment:
            return None
        path = unquote(p.path).rstrip("/")
        host = p.hostname
    except (ValueError, TypeError, UnicodeError):
        return None
    if host in ("npmjs.com", "www.npmjs.com"):
        m = re.fullmatch(r"/package/((?:@" + NAME + r"/)?" + NAME + r")", path)
        if m:
            return "npm", "https://registry.npmjs.org/" + quote(m[1], safe="") + "/latest"
    if host == "pypi.org":
        m = re.fullmatch(r"/project/(" + NAME + r")", path)
        if m:
            return "pypi", "https://pypi.org/pypi/" + quote(m[1], safe="") + "/json"
    if host == "crates.io":
        m = re.fullmatch(r"/crates/(" + NAME + r")", path)
        if m:
            return "crates", "https://crates.io/api/v1/crates/" + quote(m[1], safe="")
    if host == "formulae.brew.sh":
        m = re.fullmatch(r"/(formula|cask)/(" + NAME + r")", path)
        if m:
            return m[1], "https://formulae.brew.sh/api/" + m[1] + "/" + quote(m[2], safe="") + ".json"
    if host == "addons.mozilla.org":
        m = re.fullmatch(r"/(?:[A-Za-z-]+/)?firefox/addon/(" + NAME + r")", path)
        if m:
            return "amo", "https://addons.mozilla.org/api/v5/addons/addon/" + quote(m[1], safe="") + "/"
    if host == "raw.githubusercontent.com" and re.fullmatch(
            r"/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:custom_components/[A-Za-z0-9_]+/manifest\.json|hacs\.json)", path):
        if all(x not in (".", "..") for x in path.split("/")):
            return ("hacs" if path.endswith("/hacs.json") else "ha-manifest"), url
    return None


def text(value):
    if isinstance(value, str) and 0 < len(value) <= 256 and all(32 <= ord(c) < 127 for c in value):
        return value
    return None


def parse_metadata(kind, raw):
    if not isinstance(raw, dict):
        raise ValueError("Expected JSON object")
    if kind == "npm":
        out = {"version": text(raw.get("version")), "license": text(raw.get("license"))}
    elif kind == "pypi":
        info = raw["info"]
        out = {"version": text(info.get("version")), "requires_python": text(info.get("requires_python")),
               "license_expression": text(info.get("license_expression"))}
    elif kind == "crates":
        info = raw["crate"]
        out = {"version": text(info.get("max_stable_version")), "updated_at": text(info.get("updated_at"))}
    elif kind == "formula":
        out = {"version": text(raw["versions"].get("stable")), "license": text(raw.get("license"))}
    elif kind == "cask":
        out = {"version": text(raw.get("version"))}
    elif kind == "amo":
        out = {"version": text(raw["current_version"].get("version")), "last_updated": text(raw.get("last_updated"))}
    elif kind == "ha-manifest":
        out = {"version": text(raw.get("version")), "domain": text(raw.get("domain")),
               "iot_class": text(raw.get("iot_class"))}
        for key in ("requirements", "dependencies", "after_dependencies"):
            value = raw.get(key, [])
            if not isinstance(value, list) or len(value) > 100 or any(text(x) is None for x in value):
                raise ValueError("Invalid manifest field")
            out[key] = sorted(value)
        if not out["domain"]:
            raise ValueError("Missing domain")
        return out
    elif kind == "hacs":
        out = {"minimum_homeassistant": text(raw.get("homeassistant")),
               "content_in_root": raw.get("content_in_root") if type(raw.get("content_in_root")) is bool else None}
        if not any(v is not None for v in out.values()):
            raise ValueError("No machine-readable compatibility field")
        return out
    else:
        raise ValueError("Unknown adapter")
    if not out.get("version"):
        raise ValueError("Version unavailable")
    return out
