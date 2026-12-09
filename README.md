# livetv-data

The static catalog for the LiveTV Android app (TV Lens / OTT Watch). It replaces the
retired `livetvapi.apyhi.com` backend: every screen of the app reads one JSON file from here
instead of calling the server.

- **What it is:** a frozen copy of the old API's answers, scraped once, cleaned and checked.
- **Size:** 13,093 JSON files, about 72 MB (about 16 MB gzipped), for 7 languages:
  English, Hindi, Marathi, Kannada, Punjabi, Tamil, Telugu.
- **Where it is served:** uploaded separately; the upload gives one base URL
  (see [Hosting](#hosting)).
- **App side:** branch `task/static-catalog` of the `liveTV` repo.

Contents:
1. [How the data is organised](#how-the-data-is-organised)
2. [How the app uses it](#how-the-app-uses-it)
3. [Hosting](#hosting)
4. [Testing locally](#testing-locally)
5. [Re-scraping and changing the data](#re-scraping-and-changing-the-data)
6. [Known limits](#known-limits)

---

## How the data is organised

### Repo layout

| Path | What |
|---|---|
| `public/v1/` | **The catalog.** One JSON file per request the app makes. This is the only folder to upload. |
| `scraper/catalog_key.py` | The file naming rule. **Must stay identical to `StaticCatalogKey.kt` in the app.** |
| `scraper/scrape.py` | The crawler and all clean-up steps (see below). |
| `scraper/api.py` | Signed client for the old API (works only while that API is up). |
| `scraper/check.py` | Integrity check of everything under `public/v1/`. |
| `scraper/serve.py` | Local test server that behaves like a real host (case-sensitive). |
| `scraper/state/manifest.json` | Every request the scraper made, its file name and its status (`ok`, `empty`, failed). |
| `scraper/state/image_status.json`, `youtube_oembed.json` | Caches of the image and YouTube checks, so re-runs are fast. |
| `scraper/REPORT.md` | Last scrape report: counts, size, failures, image hosts. |
| `scraper/languages_all.json` | The old server's full language list, kept for reference. |

### One file per request

The old app called URLs like this:

```
GET v4/prod/movies?genre=Action&is_old=false&languages=[Hindi]&page=1&user_id=…&app_version=…
```

The same request now reads this file:

```
GET v1/movies/genre=Action/is_old=false/lang=Hindi.json
```

Each file holds **exactly the JSON the old server returned** for that request, after the
clean-up described below. The app's existing models parse it unchanged.

### The file naming rule

`v1/<endpoint>/<param>=<value>/<param>=<value>….json`

1. **Endpoint:** the API path after `v4/prod/`, e.g. `home`, `ott-movies`, `push-details`.
2. **Dropped params.** These are per-user or per-device and never change the answer:
   `app_version, user_id, package_id, os_platform, country, countries, is_logged, page`.
3. **Remaining params** are sorted by name, and each becomes one folder level. The last one
   gets `.json`. A request with no params is `v1/<endpoint>.json`.
4. **`languages`** becomes `lang=<one language>`. The app sends a list like `[Tamil]`. The
   first language in the list that the catalog supports is used; if none is, English.
5. **`category`** is lower-cased, because the app sends both `News` and `news`. Both map to one file.
6. **Unsafe values.** A value with characters outside `A-Z a-z 0-9 . _ + -`, or longer than
   80 characters, becomes `h-<first 16 hex chars of its SHA-1>`.
   Example: `posts?key_id=<long id>` → `posts/key_id=h-b91017ef9a08071d.json`.

File names are **case-sensitive**: `lang=Hindi` and `lang=hindi` are different files.

The rule exists twice, and the two copies must match:
- `scraper/catalog_key.py`. It ends with test cases; run `python3 scraper/catalog_key.py`.
- `app/src/main/java/com/livetv/freelivetv/movies/networking/StaticCatalogKey.kt`, tested
  by `StaticCatalogKeyTest`.

### Folders

| Folder / file | Files | What it holds | Example |
|---|---|---|---|
| `languages.json` | 1 | The language picker list (7 languages, native names) | `languages.json` |
| `ott-platforms.json`, `ott-genres.json`, `ott-countries.json` | 3 | OTT filters | `ott-platforms.json` |
| `games.json` | 1 | Games root (the Games tab is hidden) | `games.json` |
| `home/` | 70 | Each tab's feed: rails, banners, ordering | `home/lang=Telugu/pageLocation=series.json` |
| `ott-home/` | 77 | The Streaming tab and each platform's page | `ott-home/lang=Telugu/pageLocation=jw_IN_232.json` |
| `genres/`, `categories/` | 21 | Genre chips, news categories | `genres/lang=Telugu/type=movies.json` |
| `movies/` | 981 | YouTube movie lists and movie details | `movies/lang=Punjabi/movie_id=youtube_pnX-bJgaSCs.json` |
| `series/` | 797 | Series lists, seasons and episodes | `series/is_popular=true.json` |
| `ott-movies/` | 5,074 | OTT movie details, with offers and similar titles | `ott-movies/lang=Telugu/movie_id=jw_tm44615.json` |
| `ott-series/` | 3,472 | OTT series details | `ott-series/lang=Telugu/series_id=jw_ts58008.json` |
| `posts/` | 1,876 | News posts and their related videos | `posts/key_id=h-b91017ef9a08071d.json` |
| `publishers/` | 205 | Channel/publisher pages and their posts | `publishers/key_id=youtube_IndianSuperLeague/lang=Marathi/posts=true.json` |
| `push-details/` | 497 | Items opened from a notification or a home card | `push-details/lang=Telugu/query=series_youtube_PLVq….json` |
| `games/` | 18 | Game streams (tab hidden) | `games/game_id=h-a60951ff57265768.json` |

Details that don't depend on language (most of `posts/` and `series/`) have no `lang=` level.

### Rules the data follows

The aim is **a small catalog where everything works**: no dead taps, no empty rails, no 404s.

1. **First page only.** Every list is page 1 of the old API, about 10 items. There are no
   `page=2` files; the app ends lists itself (see below).
2. **Every item opens.** An item stays in a list only if its detail file exists. Items whose
   detail could not be fetched were removed from every list that showed them.
3. **Videos were checked.** The YouTube videos on detail pages, and music tracks, were
   checked through YouTube's oEmbed endpoint. Private, deleted and non-embeddable videos
   were removed. Twitch streams were removed too, because a frozen copy of a live stream is
   never live.
4. **Images were checked.** Items whose only image was dead were removed (several hundred
   Amazon/IMDb, JustWatch and discovery+ URLs).
5. **Nothing empty is linked.** Genre chips, platform tiles and rails with no content were
   removed. The Viu platform had nothing left and is gone.
6. **No user data.** `upvoted_by`, `downvoted_by`, `self_liked`, `self_disliked` and
   `favourite` were stripped from every response.
7. **Empty answers are files too.** When the old server answered a request with nothing
   (status `empty` in the manifest), that empty answer is published. The app then shows its
   "No data" state instead of an error.
8. **One country.** Everything was scraped as India (`IN`).

---

## How the app uses it

All of this lives in the `liveTV` repo, package `com.livetv.freelivetv.movies`.

### The request path

```
Screen → ViewModel → Repository → Retrofit (LiveTvApi, unchanged)
       → OkHttp StaticCatalogInterceptor  ── rewrites the URL ──→  <BASE_URL><file>.json
```

Retrofit still builds the old request (`v4/prod/home?pageLocation=…`).
`networking/StaticCatalogInterceptor.kt` turns it into a file request before it leaves the
phone. None of the ~170 `Repository` functions or their models had to change.

For each request, the interceptor does one of these:

| Request | What happens | Network? |
|---|---|---|
| GET, page 1 | URL rewritten to `BASE_URL + StaticCatalogKey.key(…)` | Yes, one file |
| GET with `page > 1` | Answered on the phone with `[]`, which ends the list | No |
| POST / PUT / DELETE | Answered on the phone with `200 "ok"` | No |
| `search`, `favourites`, `ott-check-preferences`, `ott-recommendations`, `ott-recommended-questions` | Answered on the phone with `404 {}` | No |

**Why an interceptor:** static hosts and storage buckets (S3, Wasabi, CDNs) ignore query
strings and serve by path only. To them, `home?pageLocation=movies` and
`home?pageLocation=series` are the same file. The interceptor moves the query into the path,
which is why changing the base URL alone would not work.

### Where things are set

| What | Where |
|---|---|
| Catalog URL (release) | `helpers/Utils.kt` → `BASE_URL`. Set it to `<base URL>/v1/` once the catalog is uploaded |
| Catalog URL (debug builds, at runtime) | Menu → debug base-URL box (`MenuActivity`), saved as `LIVE_TV_BASE_URL` |
| Naming rule and supported languages | `networking/StaticCatalogKey.kt` (`SUPPORTED_LANGS`, `DROP`, `CASE_FOLD`) |
| Interceptor | `networking/StaticCatalogInterceptor.kt`, added in `networking/Apifactory.kt` |
| Debug logging | Debug builds log each request under the tag `StaticCatalog`, and print `MISS` for non-2xx answers |

### What moved onto the phone

- **Favourites and likes** are stored only in Room (`room/LiveTvDb`, tables `Favourites` and
  `LikeDislike`). The Favourites screen reads Room; nothing goes to a server.
- **Removed:** login, search, recommendations and personalised rails, device registration
  (`users` POST), `DataCollector`, vote counts.
- **Hidden tabs:** Music (already empty on the old server) and Games (all Twitch). News took
  Music's place in the bottom bar.

### Languages in the app

- The picker reads `languages.json` and is single choice.
- A user who saved several languages on an older version gets the first supported one.
- Each screen downloads one file for the chosen language, so more languages cost the app nothing.

### Tests in the app repo

```bash
./gradlew testLiveTvDebugUnitTest --tests '*StaticCatalog*'
```

- `StaticCatalogKeyTest`: the naming rule, with fixed examples.
- `StaticCatalogFilesTest`: reads **this** repo, which must be cloned next to `liveTV` (or
  pass `-Dlivetv.data=<path>`). It parses every file into the app's models and checks that
  every file name matches what the app would ask for. Last result: 13,093 checked, 0 failures.

---

## Hosting

The catalog is uploaded separately, which gives one **base URL**. This repo has no
deploy setup of its own.

### What to hand over

The contents of `public/` (the `v1/` folder inside it). Nothing else in this repo is uploaded.

### What the host must do

The app depends on these. Send this list along with the files.

1. **Keep the paths exactly.** `public/v1/home/lang=Hindi/pageLocation=movies.json` must be
   reachable at `<base host>/v1/home/lang=Hindi/pageLocation=movies.json`. File names contain
   `=`, which is a normal path character and needs no encoding.
2. **Case-sensitive.** `lang=Hindi` and `lang=hindi` are different files; nothing may change case.
3. **HTTPS.** The app allows plain HTTP only to `127.0.0.1` (local testing).
4. **A missing file returns an error status**, 404 (or 403). Never a 200 with an HTML page,
   so no "single-page app" fallback to `index.html`.
5. **Headers** (recommended): `Content-Type: application/json; charset=utf-8` and
   `Cache-Control: public, max-age=86400`. Gzip/brotli if available; the JSON shrinks to about a fifth.
6. **No dotfiles.** macOS leaves `.DS_Store` files in `public/`; they shouldn't be uploaded.
7. **Public read, no auth.** The app sends no credentials.

### When the base URL arrives

1. Check it with the commands below.
2. Quick test on a phone: paste the URL into the debug base-URL box in a debug build's menu,
   and go through every tab. `adb logcat -s StaticCatalog` shows each file the app loads and any `MISS`.
3. Set `BASE_URL` in `helpers/Utils.kt` (liveTV repo) to `<base URL>/v1/`, keeping the
   trailing slash, and ship a release.

```bash
BASE=https://<base host>/v1
# 1. A file loads, with the right type
curl -sI $BASE/languages.json | grep -iE "^HTTP|content-type"
# 2. Case matters and missing files fail: expect 200, then 404 (or 403)
curl -so /dev/null -w "%{http_code}\n" $BASE/posts/category=news/lang=Hindi.json
curl -so /dev/null -w "%{http_code}\n" $BASE/posts/category=News/lang=Hindi.json
# 3. 50 random files all load: expect one line, "50 200"
(cd public/v1 && find . -name '*.json' | sed 's|^\./||' | sort -R | head -50 \
  | while read f; do curl -so /dev/null -w "%{http_code}\n" "$BASE/$f"; done | sort | uniq -c)
```

---

## Testing locally

```bash
python3 scraper/serve.py 5005            # serves public/ at http://127.0.0.1:5005/v1/
adb reverse tcp:5005 tcp:5005            # lets the emulator or phone reach it
```

In a debug build, open the menu and set the base URL to `http://127.0.0.1:5005/v1/`.

Use `serve.py`, not `python3 -m http.server`. macOS file names ignore case, so the plain
server would answer `category=News` with the `category=news` file, while every real host
returns 404. `serve.py` returns 404 the way a real host would, so case bugs show up locally.

---

## Re-scraping and changing the data

**The scraper can only fetch while the old API (`livetvapi.apyhi.com`) is up.** After it
shuts down, the data can still be cleaned and pruned, but not extended.

### Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r scraper/requirements.txt
```

The API signing key is read at runtime from `../liveTV/app/build.gradle`, or from the
`LIVETV_PRIVATE_KEY` environment variable. It is never written to disk or printed.

### Commands

```bash
.venv/bin/python scraper/scrape.py                    # full run, all languages (resumable)
.venv/bin/python scraper/scrape.py --combos en,hi     # only some languages
.venv/bin/python scraper/scrape.py --retry-failed     # also retry requests that failed before
.venv/bin/python scraper/scrape.py --prune-only       # re-run the clean-up on what's on disk, no fetching
.venv/bin/python scraper/scrape.py --fix-images-only  # re-check images only
.venv/bin/python scraper/check.py                     # integrity check
```

- **Resumable:** every request is recorded in `scraper/state/manifest.json`. A re-run skips
  what already succeeded, so a crash or a dropped connection costs nothing.
- **Re-scrape just before the shutdown** to start with the freshest catalog.
- Environment overrides: `SCRAPER_COUNTRY` (default `IN`), `SCRAPER_USER_ID`, `LIVETV_GRADLE`.

### Clean-up steps (run in this order on every run)

1. Rebuild the "detail exists" index from the whole manifest.
2. Publish empty answers as files.
3. Drop languages that aren't in `PUBLISHED_LANGS`.
4. Remove items with dead images.
5. Prune list items whose detail is missing or whose video doesn't play.
6. Drop genre chips with no content.
7. Drop platform tiles with no page.
8. Drop dead games.
9. Write `REPORT.md`.

### `check.py` results

`check.py` verifies that every file parses, every listed item has its detail file, no rail
is empty, and no user data is left. **It currently reports 40 known, harmless failures:**
- 33 empty `games/` and `categories/` files (the Games tab is hidden);
- 7 empty `ott-home/…/pageLocation=jw_IN_158.json` files, one per language. They are Viu's
  pages; its tile was removed, so nothing links to them.

Anything beyond those 40 needs a look before handing the files over.

### Adding or removing a language

1. Update `SUPPORTED_LANGS` in `scraper/catalog_key.py` **and** in `StaticCatalogKey.kt` (app).
2. Update `COMBOS` and `PUBLISHED_LANGS` in `scraper/scrape.py`.
3. Update `public/v1/languages.json`, the picker list. Copy entries from `scraper/languages_all.json`.
4. Scrape (only possible while the old API is up), run `check.py` and the app's tests, then upload the files again.

### Changing the naming rule

Change `catalog_key.py` and `StaticCatalogKey.kt` together, regenerate the files under the
new names, and release the app and the data at the same time. App versions already
installed keep asking for the old names, so the old files must stay until they are gone.

---

## Known limits

- **Frozen.** YouTube videos get deleted over time, live news channels get new stream ids
  when they restart, and news posts only get older. Nothing refreshes once the old API is gone.
- **Page 1 only:** about 10 items per list, with no "load more".
- **India only:** users elsewhere see the Indian catalog, including titles blocked in their country.
- **Older app versions** call `livetvapi.apyhi.com` directly and stop working when it shuts down.
- **Duplicates from the old data** remain in a few rails (e.g. a news channel listed twice).
