"""Tests for the films source (sources/films.py).

TMDB itself is not called. What is tested is what the source does with its
answers: which films are asked for, what is shown, and that nothing from
TMDB reaches the arc as markup.
"""

from __future__ import annotations

import asyncio
import datetime
import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[3] / "services" / "sources" / "films.py"
_spec = importlib.util.spec_from_file_location("films_source", _PATH)
films = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(films)

TODAY = datetime.date(2026, 12, 25)


def movie(n, **over):
    m = {"id": n, "title": f"Film {n}", "original_title": f"Film {n}",
         "poster_path": f"/p{n}.jpg", "release_date": "2026-12-18",
         "overview": "Two strangers.", "vote_average": 6.4, "vote_count": 120}
    m.update(over)
    return m


# ── which films are asked for ────────────────────────────────────────────

class TestProviderId:
    @pytest.mark.parametrize("value,expected", [
        ("netflix", 8), ("Netflix", 8), (" NETFLIX ", 8),
        ("prime", 119), ("Prime Video", 119), ("disney+", 337),
        (8, 8), ("1899", 1899),
    ])
    def test_names_and_numbers(self, value, expected):
        assert films.provider_id(value) == expected

    @pytest.mark.parametrize("value", ["", None, "blockbuster", 0, -3, True])
    def test_anything_else_is_refused(self, value):
        assert films.provider_id(value) is None


class TestDiscoverParams:
    def test_newest_first_on_the_chosen_service(self):
        p = films.discover_params(8, "pt", "en-US", 2, TODAY)
        assert p["with_watch_providers"] == 8
        assert p["watch_region"] == "PT"
        assert p["sort_by"] == "primary_release_date.desc"
        assert p["page"] == 2

    def test_films_not_yet_released_are_left_out(self):
        """TMDB lists a film under a service as soon as the deal is known,
        which can be months before it can be watched there."""
        p = films.discover_params(8, "PT", "en-US", 1, TODAY)
        assert p["primary_release_date.lte"] == "2026-12-25"

    def test_only_what_the_subscription_includes(self):
        p = films.discover_params(8, "PT", "en-US", 1, TODAY)
        assert p["with_watch_monetization_types"] == "flatrate"

    def test_vote_floor_only_when_asked_for(self):
        assert "vote_count.gte" not in films.discover_params(8, "PT", "en-US", 1, TODAY)
        assert films.discover_params(8, "PT", "en-US", 1, TODAY, 20)["vote_count.gte"] == 20


# ── what is shown ────────────────────────────────────────────────────────

class TestFilmItem:
    def test_shape_the_arc_expects(self):
        item = films.film_item(movie(615665, title="Holidate", release_date="2020-10-28"))
        assert item["id"] == "tmdb-615665"
        assert item["name"] == "Holidate"
        assert item["image"] == "https://image.tmdb.org/t/p/w342/p615665.jpg"
        assert item["page"]["title"] == "Holidate (2020)"
        assert item["title"] == "Holidate" and item["year"] == "2020"

    def test_long_titles_are_shortened_for_the_arc_only(self):
        long = "Love Scam Aur Dhokha: The Sukesh Chandrashekhar Story"
        item = films.film_item(movie(1, title=long))
        assert len(item["name"]) == films.NAME_MAX and item["name"].endswith("...")
        assert item["title"] == long          # what a search would need
        assert item["page"]["title"].startswith(long)

    @pytest.mark.parametrize("broken", [
        {"poster_path": None}, {"poster_path": ""}, {"title": ""}, {"title": None}, {"id": None}])
    def test_a_film_that_cannot_be_shown_is_left_out(self, broken):
        assert films.film_item(movie(1, **broken)) is None

    def test_no_release_date_means_no_year_in_the_title(self):
        item = films.film_item(movie(1, title="Untitled", release_date=""))
        assert item["page"]["title"] == "Untitled"


class TestPageBody:
    def test_nothing_from_tmdb_becomes_markup(self):
        """The arc renders the page with innerHTML."""
        body = films.film_page_body(movie(
            1, title="A", original_title='<img src=x onerror="alert(1)">',
            overview='He said <script>alert("x")</script> & left.'))
        assert "<script>" not in body and "<img" not in body
        assert "&lt;script&gt;" in body and "&amp; left" in body

    def test_shows_date_rating_and_overview(self):
        body = films.film_page_body(movie(1))
        assert "2026-12-18" in body and "6.4 / 10" in body and "Two strangers." in body

    def test_no_rating_before_anyone_has_voted(self):
        body = films.film_page_body(movie(1, vote_count=0, vote_average=0))
        assert "/ 10" not in body

    def test_original_title_only_when_it_differs(self):
        assert "Vinterviken" in films.film_page_body(
            movie(1, title="JJ+E", original_title="Vinterviken"))
        assert films.film_page_body(movie(1)).count("Film 1") == 0

    def test_tmdb_is_credited_on_every_page(self):
        assert "TMDB" in films.film_page_body(movie(1))
        assert "TMDB" in films.film_page_body({"id": 1, "title": "Bare"})


class TestBuildFilms:
    def test_keeps_order_and_stops_at_count(self):
        pages = [[movie(1), movie(2)], [movie(3), movie(4)]]
        assert [f["tmdb_id"] for f in films.build_films(pages, 3)] == [1, 2, 3]

    def test_a_film_on_two_pages_is_listed_once(self):
        """Pages shift while they are read when a film is added in between."""
        pages = [[movie(1), movie(2)], [movie(2), movie(3)]]
        assert [f["tmdb_id"] for f in films.build_films(pages, 10)] == [1, 2, 3]

    def test_unshowable_films_do_not_count(self):
        pages = [[movie(1, poster_path=None), movie(2), movie(3)]]
        assert [f["tmdb_id"] for f in films.build_films(pages, 2)] == [2, 3]


# ── the service ──────────────────────────────────────────────────────────

def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _service(pages):
    svc = films.FilmsService()
    svc._provider, svc._count = 8, 40
    asked = []

    async def fetch_page(page):
        asked.append(page)
        return pages[page - 1] if page <= len(pages) else []
    svc._fetch_page = fetch_page
    return svc, asked


def test_reads_pages_until_it_has_enough():
    full = lambda start: [movie(start + i) for i in range(20)]
    svc, asked = _service([full(1), full(100), full(200)])
    run(svc._fetch_films())
    assert asked == [1, 2] and len(svc._films) == 40


def test_reads_one_more_page_when_posters_are_missing():
    page1 = [movie(i, poster_path=None if i <= 3 else f"/p{i}.jpg") for i in range(1, 21)]
    full = lambda start: [movie(start + i) for i in range(20)]
    svc, asked = _service([page1, full(100), full(200), full(300)])
    run(svc._fetch_films())
    assert asked == [1, 2, 3] and len(svc._films) == 40


def test_a_short_last_page_ends_the_reading():
    svc, asked = _service([[movie(1), movie(2)]])
    run(svc._fetch_films())
    assert asked == [1] and len(svc._films) == 2


def test_play_says_plainly_that_no_tv_is_connected():
    """Not built yet. The command must not be accepted and then do nothing."""
    svc, _ = _service([[movie(7)]])
    run(svc._fetch_films())
    assert run(svc.handle_command("play_film", {"id": "tmdb-7"})) == \
        {"played": False, "reason": "no_tv"}


def test_nothing_here_claims_the_audio():
    """A film is watched on a TV; the BeoSound's music is none of its business."""
    assert films.FilmsService.player is None
