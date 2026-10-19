"""Restore/export browser cookies in the Go session JSON format."""

import re
from datetime import datetime, timezone
from http.cookiejar import Cookie, CookieJar


def _expiry(value: str | None) -> int | None:
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.year == 1:  # Go's zero timestamp means a session cookie.
            return None
        if date.tzinfo is None:
            raise ValueError
        return int(date.timestamp())
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        raise ValueError("Saved cookie expiry is invalid.") from None


def restore_cookies(records: list[dict] | None, host: str) -> CookieJar:
    jar = CookieJar()
    if records is None:
        return jar
    if not isinstance(records, list):
        raise ValueError("Saved cookies must be a list.")
    allowed_domains = {host, f".{host}", "ismartlife.me", ".ismartlife.me"}
    for item in records:
        if not isinstance(item, dict):
            raise ValueError("Saved cookie is invalid.")
        name, value = item.get("name"), item.get("value")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
            or not isinstance(value, str)
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise ValueError("Saved cookie name or value is invalid.")
        domain = item.get("domain") or host
        path = item.get("path") or "/"
        if not isinstance(domain, str) or domain not in allowed_domains:
            raise ValueError("Saved cookie domain does not match the selected region.")
        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or any(ord(c) < 32 for c in path)
        ):
            raise ValueError("Saved cookie path is invalid.")
        expiry = _expiry(item.get("expires"))
        jar.set_cookie(
            Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=bool(item.get("domain")),
                domain_initial_dot=domain.startswith("."),
                path=path,
                path_specified=True,
                secure=bool(item.get("secure", False)),
                expires=expiry,
                discard=expiry is None,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": None} if item.get("httpOnly", False) else {},
                rfc2109=False,
            )
        )
    jar.clear_expired_cookies()
    return jar


def export_cookies(jar: CookieJar) -> list[dict]:
    jar.clear_expired_cookies()
    return [
        {
            "name": cookie.name,
            "value": cookie.value,
            "domain": cookie.domain if cookie.domain_specified else "",
            "path": cookie.path,
            "secure": cookie.secure,
            "httpOnly": cookie.has_nonstandard_attr("HttpOnly"),
            "expires": (
                datetime.fromtimestamp(cookie.expires, timezone.utc)
                .isoformat()
                .replace("+00:00", "Z")
                if cookie.expires is not None
                else "0001-01-01T00:00:00Z"
            ),
        }
        for cookie in jar
    ]
