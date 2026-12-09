#!/usr/bin/env python3
"""Serve public/ locally the way a real host does, for testing the app against the catalog.

Unlike `python -m http.server`, a path must match a file name exactly, including case.
macOS file systems ignore case, so a plain server would quietly answer `category=News`
with `category=news`; real hosts (S3, Wasabi, CDNs, nginx on Linux) would 404.

usage: python scraper/serve.py [port]        (default 5005, serves ../public)
"""
import functools
import http.server
import os
import sys
import urllib.parse

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "public")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5005


def exact_case(rel):
    cur = ROOT
    for part in [p for p in rel.split("/") if p]:
        if part not in os.listdir(cur):
            return False
        cur = os.path.join(cur, part)
    return True


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".json": "application/json; charset=utf-8"}

    def send_head(self):
        rel = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        if not exact_case(rel):
            self.send_error(404, "missing (or wrong case)")
            return None
        return super().send_head()


if __name__ == "__main__":
    print(f"serving {ROOT} on http://127.0.0.1:{PORT}/v1/", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT),
                                    functools.partial(Handler, directory=ROOT)).serve_forever()
