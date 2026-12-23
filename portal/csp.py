"""Browser policy for portal HTML. Downloads have their own sandbox policy."""

import re
from urllib.parse import urlsplit


def https_origins(urls):
    """Allow only the origin of a configured resource, never its path or query."""
    origins = set()
    for url in urls:
        if not url:
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme != "https" or not parts.hostname or parts.username is not None:
                continue
            host = parts.hostname.encode("idna").decode("ascii")
            if not re.fullmatch(r"[a-zA-Z0-9._-]+", host):
                continue
            port = parts.port
        except ValueError:
            continue
        origins.add(f"https://{host}" + (f":{port}" if port and port != 443 else ""))
    return "".join(f" {origin}" for origin in sorted(origins))


def html_policy(nonce=None, logo="", fonts=(), *, oidc_form=False):
    style = f" 'nonce-{nonce}'" if nonce else ""
    directives = [
        "default-src 'none'", "base-uri 'none'", "frame-ancestors 'none'",
        "frame-src 'none'", "object-src 'none'", "script-src 'self'",
        "style-src 'self'" + style, "style-src-attr 'none'",
        "img-src 'self'" + https_origins([logo]),
        "font-src 'self'" + https_origins(face["url"] for face in fonts),
        "connect-src 'self'",
    ]
    # Some browsers apply form-action to redirects after a POST. The discovered
    # authorization server may use a different origin from the configured issuer.
    if not oidc_form:
        directives.append("form-action 'self'")
    return "; ".join(directives)
