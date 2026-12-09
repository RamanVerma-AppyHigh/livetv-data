"""File naming rule shared by the scraper and the Android app.

Keep this in lock-step with StaticCatalogKey.kt in the app. Any change here
must be mirrored there, and vice versa.

    key("v4/prod/home", {"pageLocation": "movies", "languages": "[Hindi]",
                         "countries": "IN", "user_id": "x"})
      -> "home/lang=Hindi/pageLocation=movies.json"

One data set per language; the app's language picker is single choice.
"""
import hashlib
import re

API_PREFIX = "v4/prod/"
# Params that never change the static response.
DROP = {"app_version", "user_id", "package_id", "os_platform",
        "country", "countries", "is_logged", "page"}
# Languages with a scraped data set (file names). The app requests only the languages
# it shows (StaticCatalogKey.SUPPORTED_LANGS: the 7 languages below), so for every
# request the app can make this rule gives the same name as the Kotlin one.
SUPPORTED_LANGS = ["English", "Hindi", "Marathi", "Kannada", "Punjabi", "Tamil", "Telugu"]
DEFAULT_LANG = "English"
# Params whose value the server's own callers spell in two cases: a post asks for related posts
# with its category name ("News"), the category screens with the category id ("news"). Only
# "News" has posts, and hosting is case-sensitive, so both spellings share one lowercase file.
CASE_FOLD = {"category"}
_SAFE = re.compile(r"^[A-Za-z0-9._+\-]{1,80}$")


def slug(value) -> str:
    v = str(value)
    if isinstance(value, bool):
        v = "true" if value else "false"
    if _SAFE.match(v):
        return v
    return "h-" + hashlib.sha1(v.encode("utf-8")).hexdigest()[:16]


def norm_langs(raw: str) -> str:
    """'[Hindi]' -> 'Hindi'. An old multi-language selection uses its first supported
    language ('[Tamil, Hindi, English]' -> 'Hindi'); nothing supported -> DEFAULT_LANG."""
    items = [x.strip() for x in str(raw).strip().strip("[]").split(",")]
    return next((x for x in items if x in SUPPORTED_LANGS), DEFAULT_LANG)


def norm_path(path: str) -> str:
    p = path.strip("/")
    if p.startswith(API_PREFIX):
        p = p[len(API_PREFIX):]
    return "/".join(slug(seg) for seg in p.split("/") if seg)


def key(path: str, params: dict) -> str:
    parts = []
    for k, v in params.items():
        if k in DROP or v is None:
            continue
        if k == "languages":
            parts.append(("lang", norm_langs(str(v))))
        elif k in CASE_FOLD:
            parts.append((k, slug(str(v).lower())))
        else:
            parts.append((k, slug(v if not isinstance(v, bool) else v)))
    parts.sort()
    base = norm_path(path)
    if not parts:
        return base + ".json"
    return base + "/" + "/".join(f"{k}={v}" for k, v in parts) + ".json"


def lang_param(combo):
    """App sends Kotlin List.toString(): '[English, Hindi]'."""
    return "[" + ", ".join(combo) + "]"


if __name__ == "__main__":
    assert key("v4/prod/home", {"pageLocation": "movies", "languages": "[Hindi, English]",
                                "countries": "IN", "user_id": "x"}) == \
        "home/lang=Hindi/pageLocation=movies.json"
    assert key("v4/prod/home", {"pageLocation": "Sports", "languages": "[Bengali, English, Hindi]"}) == \
        "home/lang=English/pageLocation=Sports.json"
    assert key("v4/prod/home", {"pageLocation": "home", "languages": "[Tamil]"}) == \
        "home/lang=Tamil/pageLocation=home.json"
    assert key("v4/prod/movies/", {"is_popular": "true", "languages": "[Bengali]", "page": 1}) == \
        "movies/is_popular=true/lang=English.json"
    assert key("v4/prod/ott-genres", {"user_id": "x"}) == "ott-genres.json"
    assert key("v4/prod/movies", {"genre": "[Action, Drama]"}).startswith("movies/genre=h-")
    assert key("v4/prod/posts", {"category": "News", "languages": "[Hindi]", "page": 1}) == \
        "posts/category=news/lang=Hindi.json"
    print("catalog_key ok")
