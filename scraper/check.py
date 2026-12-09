#!/usr/bin/env python3
"""Integrity check for public/v1 — must report 0 failures before deploy.

Checks:
  1. every file is valid JSON and not empty;
  2. no user data leaked (upvoted_by, self_liked, ...);
  3. every tappable item in a list has a detail file for the same language;
  4. languages.json lists only supported languages.
Runs without network or credentials (used in CI).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from catalog_key import SUPPORTED_LANGS  # noqa: E402
from scrape import PUBLISHED_LANGS  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "public", "v1")
MANIFEST = json.load(open(os.path.join(ROOT, "scraper", "state", "manifest.json")))
LEAK = {"upvoted_by", "downvoted_by", "self_liked", "self_disliked"}


def lang_of(rel):
    for seg in rel.split("/"):
        if seg.startswith("lang="):
            return seg[5:].removesuffix(".json")
    return None


def detail_paths(kind, v, lang):
    """Path of the detail file the app requests for this item (same rule as the scraper)."""
    from scrape import expand
    from catalog_key import key, lang_param
    is_detail, reqs = expand(kind, v, lang_param(lang.split("+")))
    if not is_detail or not reqs:
        return []
    path, params = reqs[0]
    return [key(path, params)]


def main():
    from scrape import item_ref, root_ancestors, NO_PRUNE  # same classifier the scraper used
    files, fails = 0, []
    for dp, _, fs in os.walk(OUT):
        for f in fs:
            if not f.endswith(".json"):
                continue
            files += 1
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, OUT)
            try:
                data = json.load(open(p, encoding="utf-8"))
            except ValueError as e:
                fails.append(f"{rel}: invalid JSON ({e})")
                continue
            if data in ([], {}, None, "") and MANIFEST.get(rel, {}).get("status") != "empty":
                fails.append(f"{rel}: empty")  # (an empty answer from the server itself is fine)
            text = json.dumps(data)
            for leak in LEAK:
                if f'"{leak}"' in text:
                    fails.append(f"{rel}: contains user data field '{leak}'")
            langs = [lang_of(rel)] if lang_of(rel) else SUPPORTED_LANGS
            top_is_item = True

            def walk(o, anc, top):
                if isinstance(o, dict):
                    for a, b in o.items():
                        walk(b, anc + [a], False)
                elif isinstance(o, list):
                    for el in o:
                        ref = item_ref(el, anc)
                        if ref and not top:
                            paths = [x for lg in langs for x in detail_paths(ref[0], ref[1], lg)]
                            if paths and not any(os.path.exists(os.path.join(OUT, x)) for x in paths):
                                fails.append(f"{rel}: {ref[0]} {ref[1]} has no detail file")
                        walk(el, anc, False)

            if rel not in NO_PRUNE:  # lookup lists: key_ids there are not content
                walk(data, root_ancestors(rel), top_is_item and "_id=" in rel)
            if rel == "languages.json":
                bad = [l.get("key_id") for l in data if l.get("key_id") not in PUBLISHED_LANGS]
                if bad:
                    fails.append(f"languages.json: unsupported languages {bad}")
    print(f"checked {files} files, {len(fails)} failures")
    for f in fails[:200]:
        print("  FAIL", f)
    sys.exit(1 if fails or files == 0 else 0)


if __name__ == "__main__":
    main()
