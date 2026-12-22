import pytest

from fakes import FakeTmdb, FakeWiki, film, movie
from movielists.matching import resolve
from movielists.model import Film, ListError, normalise

MOANAS = [movie(277834, "Moana", "2016-10-13"), movie(1241982, "Moana 2", "2024-11-21"),
          movie(1108427, "Moana", "2026-07-08")]


def ids(films, tmdb, wiki=None, overrides=()):
    resolve(films, "3d", list(overrides), wiki or FakeWiki(), tmdb)
    return [f.tmdb_id for f in films]


def override(tmdb_id, name="", year="", url="", key="3d"):
    return {"list": key, "name": name, "year": year, "url": url, "tmdb_id": tmdb_id}


def test_normalise():
    assert normalise("Amélie & the 3-D  Bee’s") == normalise("AMELIE and the 3D Bees")
    assert normalise("Moana 2") != normalise("Moana")


def test_moana_by_search():
    films = [film("Moana", "20161123"), film("Moana 2", "20241127"), film("Moana", "20260710")]
    assert ids(films, FakeTmdb(*MOANAS)) == ["277834", "1241982", "1108427"]
    # With one missing from TMDB the others must not stand in for it.
    films = [film("Moana", "20161123"), film("Moana 2", "20241127"), film("Moana", "20260710")]
    assert ids(films, FakeTmdb(*MOANAS[:2])) == ["277834", "1241982", "notfound"]


def test_moana_by_wikidata():
    wiki = FakeWiki({"Moana (2016 film)": (["277834"], [2016], ["Moana"]),
                     "Moana (2026 film)": (["1108427"], [2026], ["Moana"])})
    films = [film("Moana", "20161123", article="Moana_(2016_film)"),
             film("Moana", "20260710", article="Moana_(2026_film)")]
    tmdb = FakeTmdb(*MOANAS)
    assert ids(films, tmdb, wiki) == ["277834", "1108427"]
    assert ("GET", "/3/search/movie") not in tmdb.calls


def test_wikidata_is_rejected_when_it_is_not_that_film():
    wiki = FakeWiki(
        {"The Last Unicorn": (["1"], [1968], ["The Last Unicorn"]),  # the novel
         "Cars Toons": (["2"], [2008], ["Cars Toons"]),
         "Big Feature": (["3"], [2012], ["Big Feature"]),
         "Titanic (1997 film)": (["597"], [1997], ["Titanic"]),
         "Two Ids": (["4", "5"], [2012], ["Two Ids"])},
        {"Tokyo Mater": ("Cars Toons", "ep4"), "Little Short": ("Big Feature", None),
         "James Cameron's Titanic": ("Titanic (1997 film)", None),
         "Toons: Titanic": ("Titanic (1997 film)", None)})
    tmdb = FakeTmdb(*(movie(i, "Other", "2012-01-01") for i in (1, 2, 3, 4, 5)),
                    movie(597, "Titanic", "1997-11-18"))
    films = [film("The Last Unicorn", "20121107", article="The_Last_Unicorn"),
             film("Tokyo Mater", "20081212", "short", "Tokyo_Mater"),
             film("Little Short", "20120101", "short", "Little_Short"),
             film("Two Ids", "20120101", article="Two_Ids"),
             film("James Cameron's Titanic", "19970000", article="James_Cameron's_Titanic"),
             film("Toons: Tita Nic", "19970000", article="Toons:_Titanic")]
    assert ids(films, tmdb, wiki) == ["notfound"] * 4 + ["597"] * 2


def test_dead_or_implausible_wikidata_id_falls_back_to_search():
    wiki = FakeWiki({"A": (["404"], [2010], ["A"]), "Bee": (["9"], [2010], ["Bee"])})
    tmdb = FakeTmdb(movie(1, "A", "2010-05-01"), movie(9, "Unrelated", "1950-01-01"))
    assert ids([film("A", "20100501", article="A"), film("Bee", "20100501", article="Bee")],
               tmdb, wiki) == ["1", "notfound"]


def test_search_is_strict():
    tmdb = FakeTmdb(movie(1, "Hidden", "2012-01-01"), movie(2, "Hidden", "2012-06-01"),
                    movie(3, "Venom Rising", "2018-01-01"), movie(4, "Nearby", "2014-12-30"),
                    movie(5, "Heroes", "2010-01-01", original="Héros"),
                    movie(6, "Far", "2011-01-01"), movie(7, "Exact", "2010-01-01"),
                    movie(8, "Exact", "2011-01-01"))
    films = [film("Hidden", "20120000"), film("Venom", "20180101"), film("Nearby", "20150101"),
             film("Heros", "20100000"), film("Far", "20130000"), film("Exact", "20100000")]
    assert ids(films, tmdb) == ["notfound", "notfound", "4", "5", "notfound", "7"]


def test_short_does_not_match_a_feature():
    tmdb = FakeTmdb(movie(1, "The Master", "2016-01-01", runtime=137),
                    movie(2, "Lou", "2017-06-16", runtime=6))
    assert ids([film("The Master", "20160923", "short"), film("Lou", "20170616", "short")],
               tmdb) == ["notfound", "2"]


def test_dominant_movie_wins_among_namesakes():
    tmdb = FakeTmdb(movie(1, "The Odyssey", "2026-07-15", votes=6239),
                    movie(2, "The Odyssey", "2026-07-03", votes=788),
                    movie(3, "Him", "2025-01-01", votes=100), movie(4, "Him", "2025-02-01", votes=21),
                    movie(5, "Her", "2025-01-01", votes=49), movie(6, "Her", "2025-02-01"))
    films = [film("The Odyssey", "20260000"), film("Him", "20250000"), film("Her", "20250000")]
    assert ids(films, tmdb) == ["1", "notfound", "notfound"]


def test_runtime_tells_namesakes_apart():
    tmdb = FakeTmdb(movie(1, "Bugs", "2003-09-06", 82, votes=500), movie(2, "Bugs!", "2003-07-24", 40),
                    movie(3, "The Hole", "2010-10-16", 9), movie(4, "Mooned", "2023-12-06", 9),
                    movie(5, "Lovely", "2025-05-16", 115), movie(6, "Lovely", "2025-01-01", 10),
                    movie(7, "Lovely", "2024-10-26", 108))
    films = [film("Bugs!", "20030725", runtime=40), film("The Hole", "20100922", runtime=92),
             film("Mooned", "20231222", "short", runtime=4),
             # Nothing fits in the year itself, but a neighbouring year is no better then.
             film("Lovely", "20250502", runtime=160)]
    assert ids(films, tmdb) == ["2", "notfound", "4", "notfound"]


def test_namesake_released_over_a_year_apart():
    tmdb = FakeTmdb(movie(1, "Toys in the Attic", "2015-01-21", 0), movie(2, "Early", "2015-06-01"))
    films = [film("Toys in the Attic", "20160212", runtime=78), film("Early", "20160212")]
    assert ids(films, tmdb) == ["notfound", "2"]


def test_other_titles():
    tmdb = FakeTmdb(
        movie(1, "The Fantastic 4: First Steps", "2025-07-23", also=["The Fantastic Four: First Steps"]),
        movie(2, "The Heroine", "2015-12-12", 76, also=["Bogatyrsha"]),
        movie(3, "Other", "2015-12-12", 0, also=["Unsure"]),
        movie(4, "The Final Master", "2016-12-10", 109, also=["The Master"]),
        movie(5, "Little Friend", "1958-07-17", 67, original="Дружок"),
        movie(6, "One", "2011-01-01", also=["Twice"]), movie(7, "Two", "2011-02-01", also=["Twice"]))
    films = [film("The Fantastic Four: First Steps", "20250000"),
             film("Bogatyrsha", "20160101", runtime=79), film("Unsure", "20160101", runtime=79),
             film("The Master", "20160923", "short", runtime=5),
             film("Old thing", "19580000", other_names=["Дружок"]), film("Twice", "20110000")]
    assert ids(films, tmdb) == ["1", "2", "notfound", "notfound", "5", "notfound"]


def test_similar_titles_need_evidence():
    tmdb = FakeTmdb(
        movie(1, "Rescue", "2011-06-17", 46), movie(2, "Pehchaan 3D", "2013-02-01", 0),
        movie(3, "Minuscule 2: Mandibles from Far Away", "2019-01-30", 92),
        movie(4, "ATM", "2012-02-17", 90), movie(5, "Breathe", "2011-08-11", 9),
        movie(6, "Moana 2", "2024-11-21", 100), movie(7, "Galaxy", "2020-03-03", 0))
    films = [film("Rescue 3D", "20110617", runtime=45), film("Pehchaan 3D (Identity)", "20130201"),
             film("Minuscule 2: The Mandibles from Far Away", "20190130", runtime=92),
             film("ATM (3D)", "20120000", "short", runtime=2),
             film("Breathe 3D", "20100000", "short", runtime=9),
             film("Moana 3D", "20241121", runtime=100), film("Galaxy 3D", "20200000")]
    assert ids(films, tmdb) == ["1", "2", "3", "notfound", "notfound", "notfound", "notfound"]


def test_editions():
    tmdb = FakeTmdb(movie(1, "Avengers: Endgame", "2019-04-24", also=["Avengers Endgame: Encore"]),
                    movie(2, "The Final Cut", "2004-10-15"), movie(3, "Some Film", "2001-01-01"))
    films = [film("Avengers: Endgame Encore", "20260000"), film("The Final Cut", "20260000"),
             film("Some Film: Special Edition", "20260000")]
    assert ids(films, tmdb) == ["1", "notfound", "notfound"]
    assert [f.release_date for f in films] == ["20190000", "20260000", "20260000"]


def test_overrides():
    tmdb = FakeTmdb(*MOANAS, movie(106, "Predator", "1987-06-12"))
    films = [film("Predator", "20131217", article="Predator_(film)"), film("Moana", "20161123"),
             film("Moana", "20260710")]
    rules = [override("106", url="https://en.wikipedia.org/wiki/Predator_%28film%29"),
             override("notfound", "MOANA", "2016"), override("1", "Moana", "2026", key="imax")]
    assert ids(films, tmdb, overrides=rules) == ["106", "notfound", "1108427"]
    with pytest.raises(ListError):
        ids([film("Moana", "20161123")], tmdb, overrides=[override("999", "Moana", "2016")])


def test_year_only_films_are_ordered_by_tmdb_date():
    a = Film("a", "20180000", tmdb_date="20181107")
    assert a.sort_key == "20181107"
    assert Film("b", "20180000", tmdb_date="20170101").sort_key == "20180000"
    assert Film("c", "20180000", tmdb_date="20190101").sort_key == "20181231"
    assert Film("d", "20180305", tmdb_date="20180101").sort_key == "20180305"
