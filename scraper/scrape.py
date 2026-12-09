#!/usr/bin/env python3
"""One-time scrape of the LiveTV API into a static catalog (hosted as plain files).

Usage:
    python scraper/scrape.py                 # full run: all 7 languages, one data set each
    python scraper/scrape.py --combos en     # dry run, English only
    python scraper/scrape.py --prune-only    # re-run link pruning on what is on disk

Resumable: every request is recorded in scraper/state/manifest.json. Re-running
skips requests that already succeeded, so a crash or a network drop costs nothing.

Policy ("limited data that still keeps users"):
  * page 1 of every list only;
  * an item stays in a list only if its detail file exists and its video plays;
  * user data (upvoted_by, self_liked, ...) is stripped from every response.
"""
import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api  # noqa: E402
from catalog_key import key, lang_param, SUPPORTED_LANGS  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "public", "v1")
STATE = os.path.join(ROOT, "scraper", "state")
MANIFEST = os.path.join(STATE, "manifest.json")
YT_CACHE = os.path.join(STATE, "youtube_oembed.json")
IMG_CACHE = os.path.join(STATE, "image_status.json")

C = api.COUNTRY
# One data set per language; the app's picker is single choice.
COMBOS = {"en": ["English"], "hi": ["Hindi"], "mr": ["Marathi"], "kn": ["Kannada"],
          "pa": ["Punjabi"], "ta": ["Tamil"], "te": ["Telugu"]}
# Languages listed in the published languages.json, i.e. offered in the app. A scraped
# language goes live by adding it here (and to StaticCatalogKey.SUPPORTED_LANGS in the app).
PUBLISHED_LANGS = ["English", "Hindi", "Marathi", "Kannada", "Punjabi", "Tamil", "Telugu"]
STRIP = {"upvoted_by", "downvoted_by", "self_liked", "self_disliked", "favourite",
         "upvotes_count", "downvotes_count", "views", "view_count", "viewCount"}
HOME_TABS = ["movies", "games", "series", "News", "Sports", "Lifestyle", "others", "Music"]
DROP_TWITCH = True

# ---------------------------------------------------------------- state

manifest = {}   # key -> {"path","params","status","err","depth","kind"}
yt_cache = {}


def load_state():
    global manifest, yt_cache
    os.makedirs(STATE, exist_ok=True)
    if os.path.exists(MANIFEST):
        manifest = json.load(open(MANIFEST))
    if os.path.exists(YT_CACHE):
        yt_cache = json.load(open(YT_CACHE))


def save_state():
    tmp = MANIFEST + ".tmp"
    json.dump(manifest, open(tmp, "w"), indent=0, sort_keys=True)
    os.replace(tmp, MANIFEST)
    json.dump(yt_cache, open(YT_CACHE, "w"), indent=0, sort_keys=True)


def out_path(k):
    return os.path.join(OUT, k)


def write_json(k, data):
    p = out_path(k)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


def read_json(k):
    return json.load(open(out_path(k), encoding="utf-8"))


# ---------------------------------------------------------------- fetch

def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in STRIP}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def is_empty(d):
    return d is None or d == [] or d == {} or d == ""


def fetch(path, params, depth, kind):
    """Fetch once (resumable). Returns (key, data) or (key, None)."""
    k = key(path, params)
    m = manifest.get(k)
    # Two spellings can share a file (catalog_key.CASE_FOLD): an empty answer for one spelling
    # does not stand for the other, which may have items. An ok answer stands for both.
    same_request = m and {a: str(b) for a, b in m["params"].items()} == {a: str(b) for a, b in params.items()}
    if m and (m["status"] == "ok" or (m["status"] == "empty" and same_request)) and os.path.exists(out_path(k)):
        return k, (read_json(k) if m["status"] == "ok" else None)
    if m and m["status"] in ("fail", "dead") and not ARGS.retry_failed:
        return k, None
    try:
        data = strip(api.get(path.replace("v4/prod/", "", 1), params))
        status = "empty" if is_empty(data) else "ok"
        err = None
    except Exception as e:  # noqa: BLE001
        data, status, err = None, "fail", str(e)[:200]
    if m and m["status"] == "ok" and status != "ok":
        return k, read_json(k)  # keep the other spelling's items
    manifest[k] = {"path": path, "params": {a: b for a, b in params.items()},
                   "status": status, "err": err, "depth": depth, "kind": kind}
    if status in ("ok", "empty"):
        # an empty answer is published too: the app expects [] (as the server sent), not a 404
        write_json(k, data)
    if len(manifest) % 25 == 0:
        save_state()
    print(f"[{status:5}] d{depth} {k}" + (f"  ({err})" if err else ""), flush=True)
    return k, (data if status == "ok" else None)


# ---------------------------------------------------------------- harvesting

ID_FIELDS = ("movie_id", "series_id", "stream_id", "playlist_id")


def classify_key_id(ancestors, node):
    a = "/".join(ancestors).lower()
    kid = str(node.get("key_id", ""))
    if kid.startswith("live_channels"):
        return "live"
    if "publisher" in a or "channel_name" in node and "post_content" not in node:
        return "pub"
    if "live" in a:
        return "live"
    if "game" in a:
        return "game"
    if "categor" in a and "post_content" not in node:
        return "category"
    return "post"


def item_ref(node, ancestors):
    """(kind, id) for a tappable item dict, or None."""
    if not isinstance(node, dict):
        return None
    if node.get("movie_id"):
        return ("movie", str(node["movie_id"]))
    if node.get("series_id"):
        return ("series", str(node["series_id"]))
    if node.get("stream_id"):
        return ("stream", str(node["stream_id"]))
    if node.get("playlist_id"):
        return ("playlist", str(node["playlist_id"]))
    if node.get("key_id"):
        return (classify_key_id(ancestors, node), str(node["key_id"]))
    if node.get("media_id") and node.get("object_type"):
        # home "special event" rail: {media_id: jw_tm.., object_type: movie|show, mode: ott}
        return ("movie" if node["object_type"] == "movie" else "series", str(node["media_id"]))
    return None


def root_ancestors(k):
    """Context a response's own path implies for item classification. The related-
    channels list (posts?live_channels=true) is a bare top-level list of channels."""
    return ["live_channels"] if "live_channels=true" in k else []


def harvest(data, hint=None, anc0=()):
    """Return a set of (kind, value) found in a response."""
    found = set()

    def walk(o, anc):
        if isinstance(o, dict):
            ref = item_ref(o, anc)
            if ref:
                found.add(ref)
            if o.get("category_id") and not o.get("playlist_id") and "music" in "/".join(anc).lower():
                found.add(("music_cat", str(o["category_id"])))
            if o.get("platform_id"):
                found.add(("platform", str(o["platform_id"])))
            if is_platform_tile(o):
                # "Browse by platform" tiles (ott-home): {platform_name, provider_id: jw_IN_158}
                found.add(("platform", str(o["provider_id"])))
            if isinstance(o.get("category"), str) and o.get("post_content") is not None:
                found.add(("post_cat", o["category"]))
            if hint == "genre" and o.get("genre_name"):
                found.add(("genre", o["genre_name"]))
            if hint == "category" and o.get("key_id"):
                found.discard(("post", str(o["key_id"])))
                found.add(("category", str(o["key_id"])))
            if hint == "music" and o.get("category_id"):
                found.add(("music_cat", str(o["category_id"])))
            for k2, v in o.items():
                walk(v, anc + [k2])
        elif isinstance(o, list):
            for v in o:
                walk(v, anc)

    walk(data, list(anc0))
    return found


# ---------------------------------------------------------------- crawl plan

def roots(lp):
    L = {"languages": lp}
    r = [("v4/prod/home", {**L, "is_logged": "false", "pageLocation": "home", "countries": C, "page": 1}, None)]
    r += [("v4/prod/home", {**L, "pageLocation": t, "countries": C}, "music" if t == "Music" else None)
          for t in HOME_TABS]
    r += [
        ("v4/prod/home", {**L, "pageLocation": "latestNews", "countries": C, "page": 1}, None),
        ("v4/prod/home", {"is_logged": "false", **L, "pageLocation": "ott_movies_series", "countries": C, "page": 1}, None),
        ("v4/prod/ott-home", {**L, "pageLocation": "home", "countries": C}, None),
        ("v4/prod/movies", {"is_popular": "true", **L, "countries": C, "is_old": "false", "page": 1}, None),
        ("v4/prod/movies/", {"is_popular": "true", **L, "countries": C}, None),
        ("v4/prod/series", {"is_popular": "true", **L, "countries": C, "page": 1}, None),
        ("v4/prod/genres", {"type": "movies", **L, "countries": C}, "genre"),
        ("v4/prod/genres", {"type": "series", **L, "countries": C}, "genre"),
        ("v4/prod/categories", {**L, "countries": C}, "category"),
        ("v4/prod/youtube/posts/", {**L, "countries": C, "page": 1}, None),
    ]
    return r


SHARED_ROOTS = [
    ("v4/prod/languages", {"countries": C}, None),
    ("v4/prod/ott-genres", {}, None),
    ("v4/prod/ott-platforms", {"country": C}, None),
    ("v4/prod/ott-countries", {"country": C}, None),
    ("v4/prod/series/", {"is_popular": "true", "countries": C}, None),
    ("v4/prod/youtube/publishers/", {"countries": C}, None),
    ("v4/prod/posts", {"live_channels": "true", "countries": C}, None),
    ("v4/prod/games", {"countries": C}, None),
]

# kind -> (is_detail, [(path, params)])


def expand(kind, v, lp):
    L = {"languages": lp}
    if kind == "movie":
        if v.startswith("jw_"):
            return True, [("v4/prod/ott-movies", {**L, "movie_id": v, "countries": C})]
        return True, [("v4/prod/movies", {**L, "movie_id": v})]
    if kind == "series":
        if v.startswith("jw_"):
            return True, [("v4/prod/ott-series", {**L, "series_id": v, "countries": C})]
        return True, [("v4/prod/series", {**L, "series_id": v, "seasons-and-episodes": "true"}),
                      ("v4/prod/push-details", {**L, "query": f"series_{v}"})]
    if kind == "stream":
        if DROP_TWITCH and v.startswith("twitch_"):
            return True, []  # live Twitch streams are offline in a frozen catalog: drop, don't fetch
        return True, [("v4/prod/games", {"countries": C, "stream_id": v})]
    if kind == "playlist":
        return True, [("v4/prod/music-playlist-tracks", {**L, "playlist_id": v})]
    if kind == "post":
        return True, [("v4/prod/posts", {**L, "key_id": v, "countries": C})]
    if kind == "live":
        # LiveChannelActivity.kt:128 prefixes the id with "live_channels_"
        kid = v if v.startswith("live_channels_") else "live_channels_" + v
        return True, [("v4/prod/posts", {"key_id": kid})]
    if kind == "pub":
        return True, [("v4/prod/publishers", {**L, "key_id": v, "posts": "true", "countries": C, "page": 1})]
    if kind == "music_cat":
        return False, [("v4/prod/music-categories", {**L, "category_id": v, "countries": C})]
    if kind == "game":
        return False, [("v4/prod/games", {"game_id": v, "countries": C})]
    if kind == "platform":
        return False, [("v4/prod/ott-home", {**L, "pageLocation": v, "countries": C}),
                       ("v4/prod/ott-movies", {**L, "platform": v, "countries": C, "page": 1})]
    if kind == "category":
        return False, [("v4/prod/posts", {**L, "category": v, "countries": C, "page": 1}),
                       ("v4/prod/youtube/publishers/", {**L, "category_JSON": v, "countries": C})]
    if kind == "post_cat":
        return False, [("v4/prod/posts", {**L, "category": v, "countries": C, "page": 1})]
    if kind == "genre":
        return False, [("v4/prod/movies", {**L, "genre": v, "countries": C, "is_old": "false", "page": 1}),
                       ("v4/prod/series", {**L, "genre": v, "countries": C, "page": 1})]
    return False, []


# ---------------------------------------------------------------- playability

YT_RE = re.compile(r"(?:youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})")


def yt_ok(vid):
    if vid in yt_cache:
        return yt_cache[vid]
    try:
        r = requests.get("https://www.youtube.com/oembed",
                         params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
                         timeout=15)
        ok = r.status_code == 200
    except requests.RequestException:
        return True  # network hiccup: don't drop on uncertainty
    yt_cache[vid] = ok
    time.sleep(0.05)
    return ok


def head_item(data):
    if isinstance(data, list):
        return data[0] if data and isinstance(data[0], dict) else None
    return data if isinstance(data, dict) else None


def video_ids(item):
    """YouTube ids referenced by the item's own (top-level / post_content) fields."""
    ids = set()
    fields = dict(item)
    if isinstance(item.get("post_content"), dict):
        fields.update({f"pc_{a}": b for a, b in item["post_content"].items()})
    for k2, v in fields.items():
        if not isinstance(v, str):
            continue
        ids.update(YT_RE.findall(v))
        if k2 in ("shortcode", "pc_shortcode") and re.fullmatch(r"[A-Za-z0-9_-]{11}", v):
            if (item.get("platform") or "youtube").lower().startswith("youtube"):
                ids.add(v)
    for k2 in ("movie_id", "key_id", "stream_id"):
        v = str(item.get(k2, ""))
        m = re.fullmatch(r"(?:live_channels_)?youtube_([A-Za-z0-9_-]{11})", v)
        if m:
            ids.add(m.group(1))
    return ids


def playable(kind, data):
    if kind == "playlist":
        return isinstance(data, list) and len(data) > 0
    item = head_item(data)
    if item is None:
        return False
    if DROP_TWITCH and kind == "stream":
        plat = str(item.get("platform", "")) + str(item.get("stream_id", ""))
        if "twitch" in plat.lower():
            return False
    ids = video_ids(item)
    if not ids:
        return True  # OTT offers, web links: nothing to check here
    return any(yt_ok(i) for i in ids)


def filter_tracks(data):
    if not isinstance(data, list):
        return data
    out = []
    for t in data:
        ids = set(YT_RE.findall(json.dumps(t))) if isinstance(t, dict) else set()
        if not ids or any(yt_ok(i) for i in ids):
            out.append(t)
    return out


# ---------------------------------------------------------------- crawl

detail_ok = {}  # (lp, kind, id) -> bool


def crawl_combo(combo):
    lp = lang_param(combo)
    print(f"\n==== {lp} ====", flush=True)
    frontier = set()
    for path, params, hint in roots(lp) + SHARED_ROOTS:
        k, data = fetch(path, params, 0, "root")
        if data is not None:
            frontier |= harvest(data, hint, root_ancestors(k))

    seen = set()
    crawl_depths(frontier, seen, lp)
    # Movie/series pages show "related" rails from genre lists named after their tags
    # (e.g. Thriller, Romance) that the genre picker does not list: fetch those too.
    crawl_depths(detail_tags(lp) - seen, seen, lp)


def detail_tags(lp):
    tags = set()
    for k, m in manifest.items():
        if m["status"] == "ok" and m["kind"] in ("movie", "series") and m["params"].get("languages") == lp:
            data = read_json(k)
            item = data[0] if isinstance(data, list) and data else data
            if isinstance(item, dict):
                tags |= {("genre", t) for t in item.get("tags") or [] if isinstance(t, str) and t}
    # A post page asks for related posts by its own category name, exactly as category_JSON spells it
    # ("News", not "news"; hosting is case-sensitive), so fetch those lists too.
    for k, m in manifest.items():
        if m["status"] == "ok" and m["params"].get("languages") == lp:
            for names in re.findall(r'"category_JSON":\s*\[([^\]]*)\]', open(out_path(k), encoding="utf-8").read()):
                tags |= {("post_cat", n) for n in re.findall(r'"([^"]+)"', names)}
    return tags


def crawl_depths(frontier, seen, lp):
    for depth in (1, 2):
        nxt = set()
        for kind, v in sorted(frontier):
            if (kind, v) in seen:
                continue
            seen.add((kind, v))
            is_detail, reqs = expand(kind, v, lp)
            if depth == 2 and not is_detail:
                continue  # page-1 lists only at depth 1
            got_any, all_ok = False, True
            for path, params in reqs:
                k, data = fetch(path, params, depth, kind)
                if data is None:
                    all_ok = False
                    continue
                got_any = True
                if kind == "playlist":
                    data2 = filter_tracks(data)
                    if data2 != data:
                        write_json(k, data2)
                        data = data2
                if is_detail and not playable(kind, data):
                    all_ok = False
                    manifest[k]["status"] = "dead"
                    os.remove(out_path(k))
                    print(f"[dead ] {k}", flush=True)
                    continue
                if depth == 1:
                    nxt |= harvest(data, "music" if kind == "music_cat" else None)
            if is_detail:
                # the first request is the one the detail screen uses
                detail_ok[(lp, kind, v)] = got_any and (all_ok or kind == "series")
        frontier = nxt
        save_state()


# ---------------------------------------------------------------- pruning

def prune_file(k, lp):
    data = read_json(k)
    removed = 0

    def ok(ref):
        kind, v = ref
        if kind not in ("movie", "series", "stream", "playlist", "post", "live", "pub"):
            return True
        if lp is None:
            return any(detail_ok.get((l, kind, v)) for l in LP_ALL)
        return bool(detail_ok.get((lp, kind, v)))

    def emptied_section(before, after):
        """True if pruning left a section dict with nothing in any of its item lists."""
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        lists = [a for a, b in before.items() if isinstance(b, list)]
        return (bool(lists) and any(before[a] for a in lists)
                and not any(after.get(a) for a in lists))

    def walk(o, anc, top):
        nonlocal removed
        if isinstance(o, dict):
            return {a: walk(b, anc + [a], False) for a, b in o.items()}
        if isinstance(o, list):
            out = []
            for el in o:
                ref = item_ref(el, anc)
                # the top-level element of a detail response is the item itself
                in_show = any(a in ("seasons", "episodes") for a in anc)  # an episode plays without its thumbnail
                if not top and ((ref and not ok(ref)) or (imageless(el) and not in_show) or empty_section(el)):
                    removed += 1
                    continue
                w = walk(el, anc, False)
                if emptied_section(el, w):
                    removed += 1  # a rail whose items were all pruned: drop the rail itself
                    continue
                out.append(w)
            return out
        return o

    is_detail = manifest[k]["kind"] in ("movie", "series", "stream", "playlist", "post", "live")
    new = walk(data, root_ancestors(k), is_detail)
    if removed:
        write_json(k, new)
    return removed


def lp_of(params):
    v = params.get("languages")
    return lang_param(sorted(v.strip("[]").split(", "))) if v else None


# Lookup lists whose entries carry a key_id but are not tappable content (pruning
# them as "posts without a detail" emptied languages.json once).
NO_PRUNE = {"languages.json", "ott-genres.json", "ott-platforms.json", "ott-countries.json"}


def prune_all():
    total = 0
    for k, m in manifest.items():
        if m["status"] != "ok" or k in NO_PRUNE:
            continue
        lp = lp_of(m["params"])
        if lp is not None and lp not in LP_ALL:
            continue
        total += prune_file(k, lp)
    print(f"pruned {total} items that had no playable detail", flush=True)
    return total


def publish_empty_answers():
    """Write a file for every request the server answered with nothing, so the app gets []
    (its old answer) instead of a 404. fetch() writes empty answers it fetches from now on."""
    todo = [(k, m) for k, m in manifest.items() if m["status"] == "empty" and not os.path.exists(out_path(k))]
    for k, m in todo:
        fetch(m["path"], m["params"], m["depth"], m["kind"])
    print(f"published {len(todo)} empty answers", flush=True)


def drop_empty_genres():
    """Genre chips open movies/series?genre=X: drop a chip whose list is empty for that language."""
    dropped = 0
    for k, m in list(manifest.items()):
        if m["status"] != "ok" or m["path"] != "v4/prod/genres":
            continue
        lp, typ = m["params"].get("languages"), m["params"].get("type")
        if lp not in LP_ALL:
            continue

        def has_items(name):
            if typ == "movies":
                p = ("v4/prod/movies", {"languages": lp, "genre": name, "countries": C, "is_old": "false", "page": 1})
            else:
                p = ("v4/prod/series", {"languages": lp, "genre": name, "countries": C, "page": 1})
            lk = key(*p)
            return manifest.get(lk, {}).get("status") == "ok" and not is_empty(read_json(lk))

        data = read_json(k)
        keep = [g for g in data if not isinstance(g, dict) or not g.get("genre_name") or has_items(g["genre_name"])]
        if len(keep) != len(data):
            dropped += len(data) - len(keep)
            write_json(k, keep)
    print(f"dropped {dropped} genre chips with no titles", flush=True)


def is_platform_tile(e):
    """Exactly a "Browse by platform" tile. Offers on title pages also carry provider_id (and
    sometimes a name) but have monetization_type/urls: they must never match."""
    return isinstance(e, dict) and set(e) <= {"platform_name", "provider_id", "icon_url"} \
        and bool(e.get("provider_id")) and bool(e.get("platform_name"))


def drop_empty_platform_tiles():
    """A platform tile opens ott-home?pageLocation=<provider_id>: drop a tile whose page is
    missing or empty for that language, so no tile opens to a blank screen."""
    dropped = 0
    for k, m in list(manifest.items()):
        lp = m["params"].get("languages")
        if m["status"] != "ok" or lp not in LP_ALL:
            continue
        data = read_json(k)
        changed = False

        def page_ok(pid):
            pk = key("v4/prod/ott-home", {"languages": lp, "pageLocation": pid, "countries": C})
            return manifest.get(pk, {}).get("status") == "ok" and not is_empty(read_json(pk))

        def walk(o):
            nonlocal changed, dropped
            if isinstance(o, dict):
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                keep = [e for e in o if not (is_platform_tile(e) and not page_ok(str(e["provider_id"])))]
                if len(keep) != len(o):
                    dropped += len(o) - len(keep)
                    o[:] = keep
                    changed = True
                for v in o:
                    walk(v)
        walk(data)
        if changed:
            write_json(k, data)
    print(f"dropped {dropped} platform tiles with no page", flush=True)


def drop_dead_games():
    """Twitch streams are dropped (they are never live in a frozen copy), which can leave
    game rails with nothing to open. Remove game sections from the home feeds unless at
    least one of their games has a non-empty games?game_id file."""
    def alive(g):
        kid = str(g.get("key_id") or "")
        if not kid:
            return False
        for lp in LP_ALL + [None]:
            params = {"game_id": kid, "countries": C}
            if lp:
                params["languages"] = lp
            k = key("v4/prod/games", params)
            if manifest.get(k, {}).get("status") == "ok" and read_json(k):
                return True
        return False

    dropped = 0
    for k, m in manifest.items():
        if m["status"] != "ok" or not k.startswith("home/"):
            continue
        data = read_json(k)

        def filtered(secs):
            nonlocal dropped
            keep = []
            for sec in secs:
                games = [g for a in ("game", "games") if isinstance(sec, dict)
                         for g in (sec.get(a) or []) if isinstance(g, dict)]
                only_games = isinstance(sec, dict) and set(
                    a for a, b in sec.items() if isinstance(b, list)) <= {"game", "games"}
                if games and only_games and not any(alive(g) for g in games):
                    dropped += 1
                    continue
                keep.append(sec)
            return keep

        if isinstance(data, list):  # most tabs: a list of sections
            new = filtered(data)
        elif isinstance(data, dict):  # pageLocation=home: {"home": [sections], ...}
            new = {a: filtered(b) if isinstance(b, list) else b for a, b in data.items()}
        else:
            continue
        if new != data:
            write_json(k, new)
    print(f"dropped {dropped} game rails with nothing playable", flush=True)


def restrict_languages():
    k = key("v4/prod/languages", {"countries": C})
    if manifest.get(k, {}).get("status") == "ok":
        # full API list kept in scraper/languages_all.json (the API itself goes away)
        src = os.path.join(os.path.dirname(__file__), "languages_all.json")
        langs = [l for l in json.load(open(src, encoding="utf-8")) if l.get("key_id") in PUBLISHED_LANGS]
        write_json(k, langs)


def rebuild_detail_ok():
    """For --prune-only: derive detail_ok from the manifest."""
    for k, m in manifest.items():
        kind = m.get("kind")
        if kind not in ("movie", "series", "stream", "playlist", "post", "live", "pub"):
            continue
        p = m["params"]
        v = (p.get("movie_id") or p.get("series_id") or p.get("stream_id") or p.get("playlist_id")
             or p.get("key_id") or str(p.get("query", "")).replace("series_", "", 1))
        if kind == "live" and v.startswith("live_channels_"):
            v = v[len("live_channels_"):]  # list items carry the bare id; see expand()
        lps = [lp_of(p)] if p.get("languages") else LP_ALL
        for lp in lps:
            prev = detail_ok.get((lp, kind, v), False)
            detail_ok[(lp, kind, v)] = prev or m["status"] == "ok"


IMG_KEYS = ("thumb", "poster", "image", "pic", "icon", "backdrop", "banner")
YT_ID_RE = re.compile(r"(?:^youtube_|youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})(?:$|[?&/])")


IMG_STATUS = {}  # url -> loads?, filled by fix_dead_images()


def imageless(el):
    """A card whose every image is dead (after fix_dead_images found no replacement)."""
    if not isinstance(el, dict) or any(isinstance(v, list) and v and isinstance(v[0], dict) for v in el.values()):
        return False  # not a card: a rail/section holding other items
    urls = [u for k in img_fields(el) for u in (el[k] if isinstance(el[k], list) else [el[k]])
            if isinstance(u, str) and u.startswith("http")]
    return bool(urls) and all(IMG_STATUS.get(u) is False for u in urls)


def empty_section(el):
    """A rail/section (no image of its own) whose item lists are all empty, as the server
    sometimes sent them (e.g. a publisher rail with posts: [])."""
    if not isinstance(el, dict) or img_fields(el):
        return False
    lists = [v for v in el.values() if isinstance(v, list)]
    return bool(lists) and not any(lists)


def img_fields(d):
    return [k for k, v in d.items() if any(s in k.lower() for s in IMG_KEYS) and isinstance(v, (str, list))]


def fix_dead_images():
    """Thumbnails on third-party CDNs (IMDb/Amazon, JustWatch, discovery+) die over time and show
    as blank cards. In each item, swap a dead image for a working one of the same item, else for
    the YouTube thumbnail of the item's own video. Image status is cached in IMG_CACHE."""
    import concurrent.futures as cf
    import urllib.request
    status = IMG_STATUS
    status.update(json.load(open(IMG_CACHE)) if os.path.exists(IMG_CACHE) else {})
    files, urls = [], set()

    def collect(o):
        if isinstance(o, dict):
            for k in img_fields(o):
                v = o[k]
                urls.update(u for u in (v if isinstance(v, list) else [v]) if isinstance(u, str) and u.startswith("http"))
            for v in o.values():
                collect(v)
        elif isinstance(o, list):
            for v in o:
                collect(v)

    for dp, _, fs in os.walk(OUT):
        for f in fs:
            if f.endswith(".json"):
                files.append(os.path.join(dp, f))
                collect(json.load(open(files[-1], encoding="utf-8")))

    def check(u):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            return u, urllib.request.urlopen(req, timeout=15).status == 200
        except Exception:
            return u, False

    todo = [u for u in urls if u not in status]
    with cf.ThreadPoolExecutor(24) as ex:
        status.update(ex.map(check, todo))
    json.dump(status, open(IMG_CACHE, "w"), indent=0, sort_keys=True)

    stats = defaultdict(int)

    def fix(o, inherited=None):
        """inherited: a working image of the enclosing item, passed into its own sub-records
        (nested dicts, seasons, episodes) but never into lists of other titles."""
        if isinstance(o, dict):
            keys = img_fields(o)
            good = inherited
            if keys:
                vals = [u for k in keys for u in (o[k] if isinstance(o[k], list) else [o[k]]) if isinstance(u, str)]
                good = next((u for u in vals if status.get(u)), None) or inherited
                if good is None:
                    vid = next((m.group(1) for v in o.values() if isinstance(v, str) for m in [YT_ID_RE.search(v)] if m), None)
                    good = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else None
                for k in keys:
                    v = o[k]
                    if isinstance(v, str) and status.get(v) is False:
                        o[k] = good or v
                        stats["fixed" if good else "unfixable"] += 1
                    elif isinstance(v, list):
                        o[k] = [good if (isinstance(u, str) and status.get(u) is False and good) else u for u in v]
            for k, v in o.items():
                fix(v, good if isinstance(v, dict) or k in ("seasons", "episodes") else None)
        elif isinstance(o, list):
            for v in o:
                fix(v, inherited)

    for p in files:
        data = json.load(open(p, encoding="utf-8"))
        before = json.dumps(data, ensure_ascii=False, sort_keys=True)
        fix(data)
        if json.dumps(data, ensure_ascii=False, sort_keys=True) != before:
            stats["files"] += 1
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"images: {len(urls)} checked, {sum(1 for u in urls if not status.get(u))} dead; "
          f"replaced {stats['fixed']}, no replacement {stats['unfixable']}, files changed {stats['files']}")


def report():
    by = defaultdict(int)
    for m in manifest.values():
        by[m["status"]] += 1
    files, size = 0, 0
    for dp, _, fs in os.walk(OUT):
        for f in fs:
            if f.endswith(".json"):
                files += 1
                size += os.path.getsize(os.path.join(dp, f))
    hosts = defaultdict(int)
    for dp, _, fs in os.walk(OUT):
        for f in fs:
            if not f.endswith(".json"):
                continue
            for h in re.findall(r"https?://([^/\"]+)", open(os.path.join(dp, f), encoding="utf-8").read()):
                hosts[h] += 1
    lines = [f"# Scrape report ({time.strftime('%Y-%m-%d %H:%M')})", "",
             f"- requests: {dict(by)}", f"- files: {files}", f"- size: {size/1e6:.2f} MB", "",
             "## URL hosts referenced", ""]
    lines += [f"- {h}: {n}" + ("  **← apyhi-owned, will die**" if "apyhi" in h else "")
              for h, n in sorted(hosts.items(), key=lambda x: -x[1])[:40]]
    lines += ["", "## Failed / dead requests", ""]
    lines += [f"- `{k}` {m['status']} {m.get('err') or ''}" for k, m in sorted(manifest.items())
              if m["status"] in ("fail", "dead")][:400]
    open(os.path.join(ROOT, "scraper", "REPORT.md"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines[:8]))


def main():
    global ARGS, LP_ALL
    ap = argparse.ArgumentParser()
    ap.add_argument("--combos", default=",".join(COMBOS))
    ap.add_argument("--prune-only", action="store_true")
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--fix-images-only", action="store_true")
    ARGS = ap.parse_args()
    combos = [COMBOS[c] for c in ARGS.combos.split(",")]
    LP_ALL = [lang_param(c) for c in combos]
    load_state()
    if ARGS.fix_images_only:
        fix_dead_images()
        return
    try:
        if ARGS.prune_only:
            rebuild_detail_ok()
        else:
            for combo in combos:
                crawl_combo(combo)
        # A page fetched in any run is a page the app can open, whether or not this run's crawl
        # reached it again: without this, a partial run prunes items (even a series' own
        # episodes, which carry its series_id) whose detail file is on disk.
        rebuild_detail_ok()
        publish_empty_answers()
        restrict_languages()
        fix_dead_images()
        prune_all()
        drop_empty_genres()
        drop_empty_platform_tiles()
        drop_dead_games()
    finally:
        save_state()
        report()


ARGS = None
LP_ALL = []

if __name__ == "__main__":
    main()
