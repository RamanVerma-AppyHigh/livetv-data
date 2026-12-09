"""Signed client for the legacy LiveTV API (livetvapi.apyhi.com).

The RSA signing key is read at runtime from the app's build.gradle (path in
LIVETV_GRADLE, default ../liveTV/app/build.gradle). It is never written to disk
or printed.
"""
import os
import re
import time

import jwt
import requests
from cryptography.hazmat.primitives import serialization
import base64

BASE = "https://livetvapi.apyhi.com/api/v4/prod/"
PACKAGE_ID = "livetv.movies.freemovies.watchtv.tvshows"
APP_VERSION = "1.2.82"
VERSION_CODE = 104
AUDIENCE = "live-tv"
USER_ID = os.environ.get("SCRAPER_USER_ID", "5c7a9e31d2f04b68")
COUNTRY = os.environ.get("SCRAPER_COUNTRY", "IN")

_GRADLE = os.environ.get(
    "LIVETV_GRADLE",
    os.path.join(os.path.dirname(__file__), "..", "..", "liveTV", "app", "build.gradle"),
)


def _load_key():
    raw = os.environ.get("LIVETV_PRIVATE_KEY")
    if not raw:
        text = open(_GRADLE, encoding="utf-8").read()
        i = text.find('"PRIVATE_KEY"')
        if i < 0:
            raise SystemExit("PRIVATE_KEY not found; set LIVETV_PRIVATE_KEY or LIVETV_GRADLE")
        j = text.find("MII", i)
        if j < 0:
            raise SystemExit("PRIVATE_KEY value not found (expected base64 DER starting with MII)")
        # value runs until the closing quote; may contain \n escapes, + "..." joins or newlines
        end = j
        while end < len(text) and text[end] not in "'\"":
            end += 1
        chunk = text[j:end]
        # handle a Groovy string split as "..." + "..." across lines
        while True:
            m = re.match(r"""["']\s*\+\s*["']([^"']*)""", text[end:])
            if not m:
                break
            chunk += m.group(1)
            end += m.end()
        chunk = re.sub(r"\\+n", "", chunk)
        raw = re.sub(r"[^A-Za-z0-9+/=]", "", chunk)
        if len(raw) < 200:
            raise SystemExit(f"PRIVATE_KEY value too short ({len(raw)} chars)")
    der = base64.b64decode(raw.replace("\\n", "").strip())
    return serialization.load_der_private_key(der, password=None)


_KEY = None
_TOKEN = (None, 0.0)
_SESSION = requests.Session()


def token():
    global _KEY, _TOKEN
    if _KEY is None:
        _KEY = _load_key()
    tok, iat = _TOKEN
    now = time.time()
    if tok and now - iat < 25 * 60:
        return tok
    tok = jwt.encode(
        {"version": VERSION_CODE, "user_id": USER_ID, "iat": int(now),
         "exp": int(now + 30 * 60), "aud": AUDIENCE},
        _KEY, algorithm="RS256",
    )
    _TOKEN = (tok, now)
    return tok


def common():
    return {"app_version": APP_VERSION, "user_id": USER_ID,
            "package_id": PACKAGE_ID, "os_platform": "android"}


def get(path, params=None, retries=3, delay=0.25):
    """GET BASE+path with the common params. Returns parsed JSON or raises."""
    q = dict(common())
    q.update(params or {})
    last = None
    for attempt in range(retries):
        try:
            r = _SESSION.get(BASE + path, params=q,
                             headers={"Authorization": token()}, timeout=30)
            time.sleep(delay)
            if r.status_code == 200:
                return r.json()
            last = RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            if r.status_code != 429 and (400 <= r.status_code < 500 or attempt >= 1):
                break  # 4xx: final; 5xx: one retry only (server-side bugs don't heal)
        except (requests.RequestException, ValueError) as e:
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise last


def post(path, body):
    b = dict(common())
    b.update(body)
    r = _SESSION.post(BASE + path, json=b, headers={"Authorization": token()}, timeout=30)
    return r.status_code, r.text[:300]
