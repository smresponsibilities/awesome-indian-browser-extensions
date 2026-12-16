"""Strict projections of remote JSON and defensive cached evidence validation."""
import re
from urllib.parse import urlsplit


def natural(value, maximum=10**30):
    return type(value) is int and 0 <= value < maximum


def short(value, maximum=256):
    return (isinstance(value, str) and 0 < len(value) <= maximum
            and all(32 <= ord(c) < 127 for c in value))


def repo_name(value):
    return short(value) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", value) and value.split("/")[1] not in (".", "..")


def api_projection(url, raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid API object")
    if raw.get("private") is True or raw.get("visibility") in ("private", "internal"):
        raise ValueError("Nonpublic API response")
    if "/search/repositories?" in url:
        if not isinstance(raw.get("items"), list) or raw.get("incomplete_results") is True:
            raise ValueError("Incomplete search response")
        result = []
        for item in raw["items"][:30]:
            if not isinstance(item, dict) or item.get("private") is True or item.get("visibility") in ("private", "internal"):
                continue
            name, ident, stars = item.get("full_name"), item.get("id"), item.get("stargazers_count")
            if repo_name(name) and natural(ident) and ident > 0 and natural(stars):
                result.append({"full_name": name, "id": ident, "stars": stars})
        return result
    if url.endswith("/releases/latest"):
        if not short(raw.get("tag_name")) or not short(raw.get("published_at"), 64):
            raise ValueError("Invalid release evidence")
        if raw.get("draft") is True or raw.get("prerelease") is True:
            raise ValueError("Unexpected release state")
        return {k: raw[k] for k in ("tag_name", "published_at")}
    if "/issues/" in url:
        if (not natural(raw.get("number")) or str(raw["number"]) != urlsplit(url).path.rsplit("/", 1)[-1]
                or raw.get("state") not in ("open", "closed") or not natural(raw.get("comments"))):
            raise ValueError("Invalid issue identity")
        updated = raw.get("updated_at")
        if updated is not None and not short(updated, 64):
            raise ValueError("Invalid issue timestamp")
        return {k: raw.get(k) for k in ("number", "state", "comments", "updated_at")}
    if (not repo_name(raw.get("full_name")) or not natural(raw.get("id")) or not raw["id"]
            or not natural(raw.get("stargazers_count")) or type(raw.get("archived")) is not bool
            or type(raw.get("disabled")) is not bool):
        raise ValueError("Invalid repository metadata")
    license_data = raw.get("license")
    if license_data is not None and not isinstance(license_data, dict):
        raise ValueError("Invalid license metadata")
    license_id = (license_data or {}).get("spdx_id")
    if license_id is not None and not short(license_id):
        raise ValueError("Invalid license ID")
    pushed = raw.get("pushed_at")
    if pushed is not None and not short(pushed, 64):
        raise ValueError("Invalid timestamp")
    value = {k: raw.get(k) for k in ("id", "full_name", "stargazers_count", "archived", "disabled", "pushed_at")}
    value["license"] = license_id
    return value


def valid_api_value(url, value):
    try:
        if "/search/repositories?" in url:
            if not isinstance(value, list) or len(value) > 30:
                return False
            raw = {"items": [dict(x, stargazers_count=x["stars"]) for x in value]}
        elif not isinstance(value, dict):
            return False
        elif url.endswith("/releases/latest") or "/issues/" in url:
            raw = value
        else:
            raw = dict(value, license={"spdx_id": value["license"]})
        return api_projection(url, raw) == value
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def cache_record(row, *, api, url, adapter_kind):
    if (not isinstance(row, dict) or not isinstance(row.get("digest"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", row["digest"])
            or type(row.get("pending")) is not bool):
        return {}
    if api and not valid_api_value(url, row.get("value")):
        return {}
    if adapter_kind and not isinstance(row.get("value"), dict):
        return {}
    return row
