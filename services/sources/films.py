#!/usr/bin/env python3
"""
BeoSound 5c — Films source (TMDB).

Shows the films most recently released on a streaming service, with posters,
for browsing on the arc. Streaming services publish no catalogue of their
own, so this asks TMDB, which knows which films are on which service in
which country.

Config (config.json), all optional:
    "films": {
        "provider": "netflix",   # or a TMDB provider id
        "region":   "SE",        # the country whose catalogue to show
        "language": "en-US",     # titles and descriptions
        "count":    60,          # how many films to list
        "min_votes": 0,          # hide films with fewer TMDB votes than this
        "apple_tv": "AA:BB:..."  # the Apple TV that GO starts films on
    }

Secret (secrets.env):
    TMDB_API_KEY — free from themoviedb.org, one per owner. TMDB's terms
    allow personal use only, so no key is shipped with the project.
    APPLE_TV_CREDENTIALS — from pairing with the Apple TV, see docs/films.md.
    Without it, and films.apple_tv, the films can be browsed but not started.

Port: 8786

This product uses the TMDB API but is not endorsed or certified by TMDB.
"""

import asyncio
import datetime
import html
import logging
import os
import sys

from aiohttp import web

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib import appletv
from lib.config import cfg
from lib.source_base import SourceBase

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [FILMS] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

TMDB_API = "https://api.themoviedb.org/3"
POSTER_BASE = "https://image.tmdb.org/t/p/w342"
ATTRIBUTION = ("This product uses the TMDB API but is not endorsed or "
               "certified by TMDB.")
REFRESH_INTERVAL = 6 * 3600   # new releases arrive daily at most
RETRY_INTERVAL = 5 * 60       # after a failed fetch
PAGE_SIZE = 20                # fixed by TMDB
MAX_COUNT = 200
NAME_MAX = 40                 # what fits under a poster on the arc

# TMDB's provider ids for the names people actually use. Anything else can
# be given as the number itself.
PROVIDERS = {
    "netflix": 8,
    "prime": 119, "prime video": 119, "amazon": 119,
    "disney": 337, "disney+": 337, "disney plus": 337,
    "hbo": 1899, "max": 1899, "hbo max": 1899,
    "apple": 350, "apple tv": 350, "apple tv+": 350,
    "skyshowtime": 1773,
    "viaplay": 76,
    "svt": 493, "svt play": 493,
    "tv4": 1944, "tv4 play": 1944,
}

# The services whose Apple TV app this knows how to drive, by TMDB id.
PROVIDER_APPS = {
    8: "netflix",
}


def provider_id(value) -> int | None:
    """A configured provider, by name or TMDB id. None if it is neither."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip().lower()
    if text.isdigit():
        return int(text) or None
    return PROVIDERS.get(text)


def discover_params(provider: int, region: str, language: str, page: int,
                    today: datetime.date, min_votes: int = 0) -> dict:
    """Query for one page of a service's films, newest release first.

    Films with a release date in the future are left out: TMDB lists a film
    under a service as soon as the deal is known, which can be months before
    it can be watched there.
    """
    params = {
        "with_watch_providers": provider,
        "watch_region": region.upper(),
        "with_watch_monetization_types": "flatrate",
        "sort_by": "primary_release_date.desc",
        "primary_release_date.lte": today.isoformat(),
        "include_adult": "false",
        "language": language,
        "page": page,
    }
    if min_votes > 0:
        params["vote_count.gte"] = min_votes
    return params


def _short(title: str) -> str:
    return title if len(title) <= NAME_MAX else title[:NAME_MAX - 3] + "..."


def film_page_body(movie: dict) -> str:
    """The film's page as HTML. Everything from TMDB is escaped: the arc
    renders this with innerHTML, and a title is not markup."""
    facts = []
    if movie.get("release_date"):
        facts.append(html.escape(movie["release_date"]))
    if movie.get("vote_count") and movie.get("vote_average"):
        facts.append(f"{movie['vote_average']:.1f} / 10")
    original = movie.get("original_title") or ""
    if original and original != movie.get("title"):
        facts.append(html.escape(original))
    parts = []
    if facts:
        parts.append(f"<p><em>{' · '.join(facts)}</em></p>")
    overview = (movie.get("overview") or "").strip()
    for paragraph in overview.split("\n"):
        if paragraph.strip():
            parts.append(f"<p>{html.escape(paragraph.strip())}</p>")
    parts.append(f"<p><small>{html.escape(ATTRIBUTION)}</small></p>")
    return "".join(parts)


def film_item(movie: dict) -> dict | None:
    """One TMDB result as an arc item, or None if it cannot be shown.

    A film without a poster is left out rather than drawn as two letters in
    a grey square: on a wall of posters that reads as something broken.
    """
    title = (movie.get("title") or "").strip()
    poster = movie.get("poster_path")
    if not title or not poster or not movie.get("id"):
        return None
    year = (movie.get("release_date") or "")[:4]
    return {
        "id": f"tmdb-{movie['id']}",
        "tmdb_id": movie["id"],
        "name": _short(title),
        "title": title,
        "original_title": movie.get("original_title") or title,
        "year": year,
        "image": POSTER_BASE + poster,
        "page": {
            "title": f"{title} ({year})" if year else title,
            "body": film_page_body(movie),
        },
    }


def build_films(pages: list, count: int) -> list:
    """Arc items from fetched pages, in order, without repeats.

    TMDB's pages shift while they are being read when a film is added in
    between, so the same film can turn up on two of them.
    """
    seen, films = set(), []
    for results in pages:
        for movie in results:
            item = film_item(movie)
            if item is None or item["id"] in seen:
                continue
            seen.add(item["id"])
            films.append(item)
            if len(films) >= count:
                return films
    return films


class FilmsService(SourceBase):
    id = "films"
    name = "Films"
    port = 8786
    # Nothing here plays through the BeoSound: a film is watched on a TV.
    player = None
    action_map = {
        "go": "select",
        "up": "up",
        "down": "down",
        "left": "back",
        "right": "select",
    }

    def __init__(self):
        super().__init__()
        self._films: list = []
        self._loaded = asyncio.Event()
        self._last_fetch: float = 0
        self._last_error: str = ""
        self._api_key = ""
        self._provider: int | None = None
        self._region = "SE"
        self._language = "en-US"
        self._count = 60
        self._min_votes = 0
        self._tv: appletv.AppleTV | None = None

    def _read_config(self):
        conf = cfg("films") or {}
        self._provider = provider_id(conf.get("provider", "netflix"))
        self._region = str(conf.get("region") or "SE").strip().upper()
        self._language = str(conf.get("language") or "en-US").strip()
        try:
            self._count = max(1, min(int(conf.get("count", 60)), MAX_COUNT))
            self._min_votes = max(0, int(conf.get("min_votes", 0)))
        except (TypeError, ValueError):
            log.warning("films.count and films.min_votes must be numbers — "
                        "using the defaults")
            self._count, self._min_votes = 60, 0

    async def on_start(self):
        self._api_key = os.environ.get("TMDB_API_KEY", "").strip()
        if not self._api_key:
            log.info("No TMDB_API_KEY in secrets.env — films source disabled")
            raise SystemExit(0)
        self._read_config()
        if self._provider is None:
            log.error("films.provider %r is not a service this knows, nor a "
                      "TMDB provider id — films source disabled",
                      (cfg("films") or {}).get("provider"))
            raise SystemExit(0)

        log.info("Listing the %d newest films on provider %d in %s (%s)",
                 self._count, self._provider, self._region, self._language)
        self._tv = self._connect_tv()
        await self.register("available")
        self._spawn(self._refresh_loop(), name="films_refresh")

    def _connect_tv(self) -> "appletv.AppleTV | None":
        """The Apple TV to start films on, if one is set up. Says in the log
        which piece is missing, since the UI can only say "not set up"."""
        identifier = str((cfg("films") or {}).get("apple_tv") or "").strip()
        credentials = os.environ.get("APPLE_TV_CREDENTIALS", "").strip()
        if not identifier and not credentials:
            log.info("No Apple TV configured — films can be browsed, not started")
            return None
        if not identifier or not credentials:
            log.warning("Starting films needs both films.apple_tv in config.json "
                        "and APPLE_TV_CREDENTIALS in secrets.env — %s is missing",
                        "films.apple_tv" if not identifier else "APPLE_TV_CREDENTIALS")
            return None
        problem = appletv.unavailable_reason()
        if problem:
            log.warning("Cannot start films on the Apple TV: %s", problem)
            return None
        if self._provider not in PROVIDER_APPS:
            log.warning("Starting films is only built for Netflix so far — "
                        "provider %d can be browsed, not started", self._provider)
        log.info("GO starts films on Apple TV %s", identifier)
        return appletv.AppleTV(identifier, credentials)

    async def on_stop(self):
        await self.register("gone")

    async def _refresh_loop(self):
        while True:
            try:
                await self._fetch_films()
                wait = REFRESH_INTERVAL
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self._last_error = f"{type(e).__name__}: {e}"
                log.error("Fetch failed: %s", self._last_error)
                wait = RETRY_INTERVAL
            finally:
                # Whatever happened, a waiting view should not wait longer.
                self._loaded.set()
            await asyncio.sleep(wait)

    async def _fetch_page(self, page: int) -> list:
        params = discover_params(self._provider, self._region, self._language,
                                 page, datetime.date.today(), self._min_votes)
        params["api_key"] = self._api_key
        async with self._http_session.get(f"{TMDB_API}/discover/movie",
                                          params=params) as resp:
            if resp.status == 401:
                raise RuntimeError("TMDB rejected the API key")
            if resp.status != 200:
                raise RuntimeError(f"TMDB returned {resp.status}")
            return (await resp.json()).get("results") or []

    async def _fetch_films(self):
        pages = []
        # A few films on each page have no poster, so read one page more
        # than the count alone would need.
        for page in range(1, self._count // PAGE_SIZE + 3):
            results = await self._fetch_page(page)
            pages.append(results)
            if len(results) < PAGE_SIZE:
                break
            if len(build_films(pages, self._count)) >= self._count:
                break
        self._films = build_films(pages, self._count)
        self._last_fetch = asyncio.get_running_loop().time()
        self._last_error = ""
        log.info("Got %d films, newest: %s", len(self._films),
                 self._films[0]["page"]["title"] if self._films else "none")

    def add_routes(self, app):
        app.router.add_get("/films", self._handle_films)

    async def _handle_films(self, request):
        # The view opens the moment the service is up; give the first fetch
        # a moment rather than answer with an empty list it will not re-ask.
        if not self._loaded.is_set():
            try:
                await asyncio.wait_for(self._loaded.wait(), timeout=8)
            except asyncio.TimeoutError:
                pass
        return web.json_response(self._films, headers=self._cors_headers())

    async def handle_status(self):
        return {
            "source": self.id,
            "name": self.name,
            "film_count": len(self._films),
            "provider": self._provider,
            "region": self._region,
            "language": self._language,
            "last_error": self._last_error,
            "api_key_set": bool(self._api_key),
            "tv_configured": self._tv is not None,
            "tv_busy": bool(self._tv and self._tv.busy),
        }

    async def handle_resync(self):
        await self.register("available")
        return {"status": "ok", "resynced": True}

    async def _play_film(self, film_id) -> dict:
        """Start a film on the TV. Answers when it is playing or has failed,
        which takes some twenty seconds: the view waits for it."""
        film = next((f for f in self._films if f["id"] == film_id), None)
        if film is None:
            return {"played": False, "reason": "unknown_film"}
        if self._tv is None:
            log.info("Play requested for %s — no TV is set up",
                     film["page"]["title"])
            return {"played": False, "reason": "no_tv"}
        service = PROVIDER_APPS.get(self._provider)
        if service is None:
            return {"played": False, "reason": "service_unsupported"}
        log.info("Starting %s on the Apple TV", film["page"]["title"])
        try:
            await self._tv.start_film(service, film["title"])
        except appletv.StartFailed as e:
            log.warning("Did not start %s: %s (%s)",
                        film["page"]["title"], e, e.reason)
            return {"played": False, "reason": e.reason, "title": film["title"]}
        log.info("Started %s", film["page"]["title"])
        return {"played": True, "title": film["title"]}

    async def handle_command(self, cmd, data):
        if cmd == "refresh":
            await self._fetch_films()
            return {"refreshed": True, "film_count": len(self._films)}
        if cmd == "play_film":
            return await self._play_film(data.get("id"))
        return {}


if __name__ == "__main__":
    service = FilmsService()
    asyncio.run(service.run())
