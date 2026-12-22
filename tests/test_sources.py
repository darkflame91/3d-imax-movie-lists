from datetime import date

import pytest

from fakes import FakeWiki
from movielists.model import ListError
from movielists.sources import imax, wikipedia_3d as wiki

TODAY = date(2026, 12, 22)


def table(rows, header=("Title", "Release date", "Runtime min", "Notes")):
    cells = "".join(f"<th>{h}</th>" for h in header)
    return f'<table class="wikitable"><tr>{cells}</tr>{"".join(f"<tr>{r}</tr>" for r in rows)}</table>'


def row(title, when, minutes="90", notes=""):
    return f"<td>{title}</td><td>{when}</td><td>{minutes}</td><td>{notes}</td>"


def link(text, path, cls=""):
    return f'<i><a href="/wiki/{path}" class="{cls}">{text}</a></i>'


def parse(html, today=TODAY):
    return wiki.parse(html, "List", today)


def feature(*rows, year="2016"):
    return f'<h2 id="F">Feature films</h2><h4 id="{year}">{year}</h4>' + table(rows)


def test_titles_links_and_reference_marks():
    films, notes, _ = parse(feature(
        row(link("Moana", "Moana_(2016_film)") + '<sup class="reference">[3]</sup>', "November 23, 2016"),
        row(link("Ouch!", "x&amp;redlink=1", "new"), "March 1, 2016"),
        row(link("Avatar: Special Edition", "Avatar_(2009_film)#Release"), "August 27, 2010"),
        row(link("Kenny Chesney", "Kenny_Chesney") + ": Summer in 3D", "April 21, 2010"),
        row(link("Ritmo a tre", "Ritmo_a_tre") + " (Rhythm in Three)", "1953"),
        row(link("Pan's Labyrinth", "Pan%27s_Labyrinth"), "2006"),
    ))
    assert [(f.name, f.release_date, f.article) for f in films] == [
        ("Moana", "20161123", wiki.WIKI + "Moana_(2016_film)"),
        ("Ouch!", "20160301", ""),
        ("Avatar: Special Edition", "20100827", ""),
        ("Kenny Chesney: Summer in 3D", "20100421", ""),
        ("Ritmo a tre", "19530000", wiki.WIKI + "Ritmo_a_tre"),
        ("Pan's Labyrinth", "20060000", wiki.WIKI + "Pan's_Labyrinth"),
    ]
    assert films[1].extra["url"] == wiki.WIKI + "List#2016"  # always something to click
    assert not notes


def test_sections_and_types():
    html = ("<h2>1914–1952 films</h2>"
            + table([row("A", "1922", "10"), row("B", "1936", "81"), row("C", "1939", "", "Short film")])
            + "<h2>Short films</h2>" + table([row("D", "2008", "55")])
            + "<h2>TV series</h2>" + table([row("E", "2011")])
            + "<h2>Cancelled releases</h2>" + table([row("F", "2011")]))
    films, _, _ = parse(html)
    assert [(f.name, f.extra["type"]) for f in films] == [
        ("A", "short"), ("B", "feature"), ("C", "short"), ("D", "short")]


def test_shared_date_cell():
    html = feature('<td>A</td><td rowspan="2">May 2, 2025</td><td>1</td><td></td>',
                   "<td>B</td><td>2</td><td>note</td>", row("C", "May 3, 2025"))
    films, _, _ = parse(html)
    assert [(f.name, f.release_date) for f in films] == [
        ("A", "20250502"), ("B", "20250502"), ("C", "20250503")]


@pytest.mark.parametrize("text, expected", [
    ("June 28, 2006", (2006, 6, 28)),
    ("28 June 2006", (2006, 6, 28)),
    ("September 28, 2012 (USA) September 22, 2010 (UK)", (2010, 9, 22)),
    ("June 28, 2006 October 31, 2008 (3D re-release)", (2006, 6, 28)),
    ("May 2014", (2014, 5, 0)),
    ("1989", (1989, 0, 0)),
    ("February 30, 2010", (2010, 0, 0)),
    ("TBA", None),
    ("", None),
])
def test_parse_date(text, expected):
    assert wiki.parse_date(text) == expected


def test_original_release_year_is_used_for_rereleases():
    films, _, _ = parse(feature(
        row("Toy Story", "October 2, 2009", notes="Originally released in 2D in 1995; re-rendered."),
        row("Ice Age 2", "March 31, 2006", notes="Originally released in 2006, re-released in China."),
        row("Spooks!", "1953", notes="Originally released in sepia tone. Released in 1950 too.")))
    assert [f.release_date for f in films] == ["19950000", "20060331", "19530000"]


def test_hints_for_the_search():
    films, _, _ = parse(feature(
        row("Old thing", "1958", "67", "OT: Дружок; Druzhok; Gorky Film Studio"),
        row("Hello, Sochi", "1975", "", "OT: Здравствуй, Сочи!"),
        row("Femmina", "1953", "90", "Also known as Bella su Misura, Beauty and Cavalieri."),
        row("Animal Play", "1980", "30 (approx.)", "Also known as Baby Animals and Games."),
        row("Qian dao", "1977", "94", "The English title is Dynasty")))
    assert [(f.runtime, f.other_names) for f in films] == [
        (67, ["Дружок"]), (0, ["Здравствуй, Сочи!"]),
        (90, ["Bella su Misura", "Beauty", "Cavalieri"]), (30, ["Baby Animals and Games"]),
        (94, ["Dynasty"])]


def test_original_year_of_a_conversion_comes_from_the_linked_film():
    def when(title, article, year, system="Filmed in 2D", notes=""):
        return (f"<td>{link(title, article)}</td><td>May 1, {year}</td><td>{system}</td>"
                f"<td>{notes}</td>")
    html = "<h2>Feature films</h2>" + table([
        when("Predator", "Predator_(film)", 2013),
        when("Dune", "Dune_(1984_film)", 2012, "", "3D conversion of the 1984 film."),
        when("Epic", "Epic", 2025, "", "3D Conversion by EYEPOP-3D."),
        when("Ramrod", "Ramrod_(film)", 1973, "Stereo Prism"),  # another film of that name
        when("Uproar", "Havoc", 2012),  # another title
        when("Heaven", "Heaven", 2012, notes="Remake of the 1961 film."),
        when("Unicorn", "Unicorn", 2012),  # a novel
        when("Delayed", "Delayed", 2021),  # Wikidata also knows an early premiere
        when("Moved", "Moved", 2012),  # a redirect
    ], ("Title", "Release date", "Camera system", "Notes"))
    wiki_data = FakeWiki({
        "Predator (film)": (["106"], [1987, 1988], ["Predator"]),
        "Dune (1984 film)": (["841"], [1984], ["Dune"]), "Epic": (["1"], [1929], ["Epic"]),
        "Ramrod (film)": (["2"], [1947], ["Ramrod"]), "Havoc": (["3"], [1961], ["Havoc"]),
        "Heaven": (["4"], [1961], ["Heaven"]), "Unicorn": ([], [1968], ["Unicorn"]),
        "Delayed": (["5"], [2018, 2021], ["Delayed"]), "Other": (["6"], [1990], ["Moved"]),
    }, {"Moved": ("Other", None)})
    films, notes, _ = parse(html)
    wiki.use_original_years(wiki_data, films, notes)
    assert {f.name: f.release_date for f in films} == {
        "Predator": "19870000", "Dune": "19840000", "Epic": "19290000", "Ramrod": "19730501",
        "Uproar": "20120501", "Heaven": "20120501", "Unicorn": "20120501",
        "Delayed": "20210501", "Moved": "20120501"}
    assert len(notes) == 2 and all("converted" not in f.extra for f in films)


def test_future_and_undated_entries_are_skipped():
    html = feature(row("Out", "December 22, 2026"), row("Tomorrow", "December 23, 2026"),
                   row("Later", "2027"), row("Sometime", ""), row("Month", "December 2026"),
                   year="2026")
    films, notes, upcoming = parse(html)
    assert [f.name for f in films] == ["Out"]
    assert sorted(upcoming) == [date(2026, 12, 23), date(2027, 1, 1), date(2027, 1, 1), date(2028, 1, 1)]
    assert len(notes) == 3
    films, _, _ = parse(feature(row("Old", ""), year="2010"))
    assert films[0].release_date == "20100000"


def test_repeated_rows_collapse_to_the_earliest():
    films, notes, _ = parse(feature(
        row(link("Cars", "Cars_(film)"), "September 4, 2026"),
        row(link("Cars", "Cars_(film)"), "October 29, 2013", notes="Originally released in 2D in 2006."),
        row(link("Moana", "Moana_(2016_film)"), "November 23, 2016"),
        row(link("Moana", "Moana_(2026_film)"), "July 10, 2026")))
    merged = wiki.merge(films, notes)
    assert [(f.name, f.release_date) for f in merged] == [
        ("Cars", "20060000"), ("Moana", "20161123"), ("Moana", "20260710")]


IMAX_HEADER = ("Title", "Year of Release", "Blu-ray", "3D Blu-ray", "4K Ultra HD Blu-ray", "Streaming", "Notes")


def imax_page(var_rows, matte_rows):
    def one(rows):
        return table(["".join(f"<td>{c}</td>" for c in r) for r in rows], IMAX_HEADER)
    return one(var_rows) + one(matte_rows)


def test_imax_qualification():
    films, notes = imax.parse(imax_page([
        ("Aquaman", "2018", "VAR", "CIH", "VAR", "VAR", ""),
        ("Black  Panther", "2018", "CIH", "CIH", "CIH", "CIH — VAR", ""),
        ("Uncharted", "2022", "CIH", "N/A", "CIH", "CIH", "shown in VAR in cinemas"),
        ("Lion King", "2019", "Full-frame", "Full-frame", "N/A", "TBD", ""),
        ("Guardians 3", "2023", "VAR", "N/A", "VAR", "VAR", ""),
    ], [
        ("Guardians 3", "2023", "CIH", "TBD", "CIH", "Open-Matte", ""),
        ("Avatar", "2009", "Open-Matte", "N/A", "TBD", "CIH", ""),
        ("Broken", "soon", "Open-Matte", "N/A", "TBD", "CIH", ""),
    ]), TODAY)
    assert [(f.name, f.release_date, f.extra["format"]) for f in films] == [
        ("Aquaman", "20180000", "VAR"), ("Black Panther", "20180000", "VAR"),
        ("Guardians 3", "20230000", "both"), ("Avatar", "20090000", "Open-Matte")]
    assert len(notes) == 1


def test_imax_layout_change_is_an_error():
    with pytest.raises(ListError):
        imax.parse("<p>moved</p>", TODAY)
    with pytest.raises(ListError):
        imax.parse(imax_page([], []).replace("Streaming", "Digital"), TODAY)
