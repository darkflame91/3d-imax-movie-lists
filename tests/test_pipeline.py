import copy
import json
from datetime import date, timedelta

import pytest

from fakes import FakeTmdb, FakeWiki, film, movie
from movielists.model import Fetched, ListError, Source
from movielists.pipeline import Pipeline
from movielists.report import Report
from movielists.store import Store
from movielists.tmdb import PAUSE, Tmdb

TODAY = date(2026, 12, 22)
MOVIES = [movie(i, f"Film {c}", f"{y}-05-01") for i, c, y in
          ((1, "A", 2001), (2, "B", 2010), (3, "C", 2005), (4, "D", 1950), (5, "E", 2020))]
A, B, C, D, E = (film(m["title"], m["release_date"].replace("-", "")) for m in MOVIES)
MISSING = film("Nowhere", "20080101")


class World:
    """A repository directory, a changeable source and a fake TMDB."""

    def __init__(self, root):
        self.root, self.tmdb, self.today = root, FakeTmdb(*MOVIES), TODAY
        self.films, self.version, self.next_release, self.error = [A, B, C], 1, None, None
        self.fetches = 0
        self.report = None

    def source(self, key="3d"):
        def fetch(http, today):
            self.fetches += 1
            if self.error:
                raise self.error
            return Fetched(copy.deepcopy(self.films), self.version, self.next_release)
        return Source(key, "T", "D", ["type", "url"], lambda http: self.version, fetch,
                      lambda f: f"{f.name} - {f.extra['url']}")

    def run(self, action, *sources):
        self.report = Report()
        self.tmdb.calls.clear()
        pipeline = Pipeline(Store(self.root), FakeWiki(), self.tmdb, self.report, self.today)
        getattr(pipeline, action)(sources or [self.source()])
        return self.report

    def change(self, *films):
        self.films, self.version = list(films), self.version + 1

    def rows(self, key="3d"):
        return [(f.name[-1], f.tmdb_id) for f in Store(self.root).load_films(self.source(key))]

    def files(self):
        return {p.name: p.read_text() for p in self.root.rglob("*") if p.is_file()}

    def override(self, *lines):
        (self.root / "overrides.csv").write_text("\n".join(("list,name,year,url,tmdb_id", *lines)))


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    assert not w.run("init").failures
    return w


def test_init_orders_newest_first(world):
    assert world.tmdb.shown() == [2, 3, 1]
    assert world.rows() == [("B", "2"), ("C", "3"), ("A", "1")]


def test_init_starts_over_and_reuses_the_list(world):
    world.tmdb.lists[1].append(4)
    world.change(A, E, MISSING)
    world.run("init")
    assert list(world.tmdb.lists) == [1] and world.tmdb.shown() == [5, 1]
    assert world.rows() == [("E", "5"), ("e", "notfound"), ("A", "1")]


def many(count):
    """A film a year, oldest first, and the same as TMDB movies with ids from 100."""
    movies = [movie(100 + i, f"Many {i}", f"{1900 + i}-05-01") for i in range(count)]
    return movies, [film(m["title"], m["release_date"].replace("-", "")) for m in movies]


@pytest.fixture
def sleeps(monkeypatch):
    calls = []
    monkeypatch.setattr("time.sleep", calls.append)
    return calls


def test_init_adds_in_bulk_with_pauses(world, sleeps):
    movies, films = many(120)
    world.tmdb.movies.update({m["id"]: m for m in movies})
    world.change(*films)
    report = world.run("init")
    assert not report.failures and not report.warnings
    assert world.tmdb.shown() == list(range(219, 99, -1))
    assert world.tmdb.calls.count(("POST", "/4/list/1/items")) == 3
    assert sleeps.count(PAUSE) == 2


def test_init_only_warns_about_a_slightly_wrong_order(world, sleeps):
    movies, films = many(40)
    world.tmdb.movies.update({m["id"]: m for m in movies})
    world.change(*films)
    world.tmdb.shuffle = lambda ids: [i for n in range(0, len(ids), 4)
                                      for i in ids[n:n + 4][::-1]]
    report = world.run("init")
    assert not report.failures
    assert report.warnings == [
        "3d: 40 of 40 movies on TMDB list 1 are out of order, by at most 3 places"]
    assert [r[1] for r in world.rows()] == [str(i) for i in range(139, 99, -1)]
    assert world.tmdb.calls.count(("GET", "/4/list/1/clear")) == 1  # not filled again
    world.change(*films, D)
    assert not world.run("update").failures
    assert world.tmdb.shown()[0] == 4


def test_init_fails_loudly_if_the_order_is_reversed_and_blocks_update(world, sleeps):
    world.tmdb.honour_sort = False
    assert "out of order" in world.run("init").failures[0]
    assert "did not finish" in world.run("update").failures[0]


def test_init_fails_loudly_if_the_list_has_other_movies(world, sleeps):
    world.tmdb.shuffle = lambda ids: ids + [5]
    assert "still shows 1 movies" in world.run("init").failures[0]
    world.tmdb.shuffle = None
    real = world.tmdb.list_ids
    world.tmdb.list_ids = lambda list_id: real(list_id)[1:]
    assert not world.run("init").failures  # accepted by TMDB, but not displayed
    world.tmdb.has = lambda list_id, movie_id: False
    assert "1 movies are missing" in world.run("init").failures[0]


def test_init_destroys_nothing_when_a_source_fails(world):
    before = world.files()
    world.error = ListError("cannot reach it")
    assert world.run("init").failures
    world.error, world.films = None, []
    assert "zero films" in world.run("init").failures[0]
    assert world.files() == before and world.tmdb.shown() == [2, 3, 1]


def test_same_tmdb_id_collapses(world):
    world.films = [B, film("Film B", "20090000")]
    world.run("init")
    assert world.rows() == [("B", "2")]


def test_an_edition_is_merged_into_its_film(world):
    world.tmdb.movies[2]["alternative_titles"] = {"titles": [{"title": "Film B Encore"}]}
    world.films = [film("Film B Encore", "20260000"), film("Film B", "20100000"), A]
    world.run("init")
    assert [(f.name, f.release_date) for f in Store(world.root).load_films(world.source())] == [
        ("Film B", "20100000"), ("Film A", "20010501")]
    world.change(film("Film B Encore", "20260000"), film("Film B", "20100000"), A, E)
    world.run("update")
    assert world.tmdb.shown() == [5, 2, 1] and len(world.rows()) == 3


def test_update_without_changes_is_free(world):
    before = world.files()
    world.run("update")
    assert not world.tmdb.calls and world.fetches == 1 and world.files() == before


def test_update_front_loads_even_old_films(world):
    world.change(A, B, C, D)
    world.run("update")
    assert world.tmdb.shown() == [4, 2, 3, 1]
    world.tmdb.movies[6] = movie(6, "Film F", "1940-01-01")
    world.change(A, B, C, D, film("Film F", "19400101"), E)
    world.run("update")
    assert world.tmdb.shown() == [5, 6, 4, 2, 3, 1]
    assert [r[0] for r in world.rows()] == ["E", "F", "D", "B", "C", "A"]


def test_update_keeps_dropped_films_and_warns_on_shrink(world, capsys):
    world.change(A, B)
    report = world.run("update")
    assert world.tmdb.shown() == [2, 3, 1] and len(world.rows()) == 3
    assert "no longer in the source, kept: Film C" in capsys.readouterr().out
    assert "shrank from 3 to 2" in report.warnings[0] and not report.failures


def test_update_refreshes_details_in_place(world):
    world.change(A, B, film("Film C", "20050607", article="Film_C"))
    world.run("update")
    row = Store(world.root).load_films(world.source())[1]
    assert (row.tmdb_id, row.release_date, row.article[-6:]) == ("3", "20050607", "Film_C")
    assert not world.tmdb.calls


def test_update_recognises_a_renamed_film_by_its_id(world, capsys):
    world.tmdb.movies[3]["original_title"] = "Le Film C"
    world.change(A, B, film("Le Film C", "20050601"))
    world.run("update")
    assert world.tmdb.shown() == [2, 3, 1] and "kept" not in capsys.readouterr().out
    assert Store(world.root).load_films(world.source())[1].name == "Le Film C"
    world.change(A, B, film("Le Film C", "20050601"), D)
    world.run("update")
    assert "already listed" not in capsys.readouterr().out


def test_failed_update_saves_nothing_and_is_repeated(world):
    before = world.files()
    world.change(A, B, C, D, E, MISSING)
    world.tmdb.fail_adding = 5
    report = world.run("update")
    assert report.failures and not report.new_notfound
    assert world.files() == before and world.tmdb.shown() == [4, 2, 3, 1]
    world.tmdb.fail_adding = None
    report = world.run("update")
    assert not report.failures and len(report.new_notfound) == 1
    assert world.tmdb.shown() == [5, 4, 2, 3, 1]


def test_one_failing_source_does_not_block_the_other(tmp_path):
    w = World(tmp_path)
    good = w.source("imax")
    bad = w.source("3d")
    bad.fetch = lambda http, today: 1 / 0
    report = w.run("init", bad, good)
    assert len(report.failures) == 1 and report.failures[0].startswith("3d: ")
    assert len(w.rows("imax")) == 3


def test_release_day_triggers_a_parse_of_an_unchanged_source(world):
    world.next_release = TODAY + timedelta(days=2)
    world.version += 1
    world.run("update")
    fetches = world.fetches
    world.films, world.next_release = [A, B, C, E], None
    world.today += timedelta(days=1)
    world.run("update")
    assert world.fetches == fetches
    world.today += timedelta(days=1)
    world.run("update")
    assert world.fetches == fetches + 1 and world.tmdb.shown()[0] == 5


def test_notfound_is_reported_once_and_retried_weekly(world, capsys):
    world.change(A, B, C, MISSING)
    assert world.run("update").new_notfound == ["3d: Nowhere - https://list#section"]
    assert "Nowhere - https://list#section (NEW)" in capsys.readouterr().out
    world.tmdb.movies[9] = movie(9, "Nowhere", "2008-01-01")
    report = world.run("update")
    assert not report.new_notfound and not world.tmdb.calls
    assert "Nowhere - https://list#section\n" in capsys.readouterr().out
    world.today += timedelta(days=7)
    world.run("update")
    assert world.tmdb.shown() == [9, 2, 3, 1] and world.rows()[0] == ("e", "9")


def test_retry_uses_what_the_csv_does_not_hold(world):
    world.change(A, B, C, film("Old thing", "19580000", other_names=["Druzhok"]))
    world.run("update")
    world.tmdb.movies[9] = movie(9, "Little Friend", "1958-07-17", also=["Druzhok"])
    world.today += timedelta(days=7)
    world.run("update")
    assert world.tmdb.shown()[0] == 9


def test_override_corrects_an_existing_row(world):
    world.override("3d,Film C,2005,,5")
    world.run("update")
    assert world.tmdb.shown() == [5, 2, 1] and world.rows()[0] == ("C", "5")
    world.run("update")
    assert not world.tmdb.calls
    world.override("3d,Film C,2005,,notfound")
    report = world.run("update")
    assert world.tmdb.shown() == [2, 1] and not report.new_notfound
    world.today += timedelta(days=30)
    world.run("update")
    assert not world.tmdb.calls  # a forced notfound is not looked up again


def test_bad_overrides_are_rejected(world):
    world.override("3d,Film C,,,5")
    with pytest.raises(ListError, match="line 2"):
        world.run("update")


def test_dry_run_touches_nothing(world, tmp_path_factory):
    before, out = world.files(), tmp_path_factory.mktemp("out")
    pipeline = Pipeline(Store(world.root), FakeWiki(), None, Report(), TODAY)
    pipeline.dry_run([world.source()], out)
    assert (out / "3d.csv").exists() and world.files() == before


def test_alert_file(world, tmp_path, monkeypatch):
    path = tmp_path / "alert.md"
    monkeypatch.setenv("ALERT_FILE", str(path))
    world.run("update").write_alert()
    assert not path.exists()
    world.change(A, B, C, film("`@octocat` <b>\n# [x](http://y)", "20080101"))
    world.run("update").write_alert()
    line = next(li for li in path.read_text().splitlines() if "octocat" in li)
    assert line.startswith("- `3d: '@octocat'") and line.endswith("`") and line.count("`") == 2


def test_tokens_are_required_and_never_in_errors(monkeypatch):
    monkeypatch.delenv("TMDB_READ_TOKEN", raising=False)
    monkeypatch.setenv("TMDB_ACCESS_TOKEN", "s3cret")
    with pytest.raises(ListError, match="TMDB_READ_TOKEN"):
        Tmdb.from_env()

    class Refusal:
        status_code = 401
        def json(self):
            return {"success": False, "status_message": "Invalid token."}
    client = Tmdb("s3cret", "s3cret")
    client.http.request = lambda *a, **k: Refusal()
    with pytest.raises(ListError) as error:
        client.clear(1)
    assert "Invalid token" in str(error.value) and "s3cret" not in str(error.value)


def test_state_files_are_json(world):
    assert json.loads((world.root / "lists.json").read_text()) == {"3d": 1}
    assert json.loads((world.root / "state.json").read_text())["3d"]["parsed"] == 3


def test_notfound_shorts_are_recorded_but_not_printed_or_alerted(world, capsys):
    short = film("Brief", "20090000", kind="short")
    world.change(A, B, C, MISSING, short)
    assert world.run("update").new_notfound == ["3d: Nowhere - https://list#section"]
    out = capsys.readouterr().out
    assert "1 notfound" in out and "Brief" not in out
    assert ("f", "notfound") in world.rows()  # "f" is the last letter of "Brief"
