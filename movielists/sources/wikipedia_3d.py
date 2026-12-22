"""3D feature and short films, from Wikipedia's two "List of 3D films" pages.

Parses the rendered HTML rather than wikitext: templates are already expanded, and row
spans (several films sharing one release-date cell) can be resolved reliably.
"""
import re
from datetime import date
from urllib.parse import quote, unquote

from bs4 import BeautifulSoup

from .. import wikidata
from ..model import Fetched, Film, ListError, Source, normalise

API = "https://en.wikipedia.org/w/api.php"
WIKI = "https://en.wikipedia.org/wiki/"
PAGES = ("List of 3D films (1914–2004)", "List of 3D films (2005–present)")
SKIP_SECTIONS = re.compile(r"\b(tv|television|cancel)", re.I)
SHORT_MINUTES = 40  # the Academy's limit; used where a section mixes shorts and features

MONTHS = {name: i for i, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"), 1)}
MONTH = "(" + "|".join(MONTHS) + ")"
YEAR = r"((?:18|19|20)\d\d)"
ORIGINAL_YEAR = re.compile(rf"originally released\b[^.;]{{0,40}}?\bin {YEAR}\b"
                           rf"|\b3D conversion of the {YEAR} film(?=\.|$)", re.I)
MADE_IN_2D = re.compile(r"\b(filmed|rendered) in 2D\b|\bre-rendered\b", re.I)  # "Camera system"
OTHER_NAMES = re.compile(r"\b(?:(OT:)|also known as|english title is|us version is called)\s*"
                         r"([^.;\[(]+)", re.I)  # OT = original title
CONVERTED = re.compile(r"\b3D conversion\b|\bre-?rendered\b", re.I)  # "Notes"


def stamp(http):
    pages = http.get_json(API, action="query", prop="revisions", rvprop="ids", redirects=1,
                          titles="|".join(PAGES), format="json", formatversion=2)
    revisions = {p["title"]: p["revisions"][0]["revid"]
                 for p in pages.get("query", {}).get("pages", []) if p.get("revisions")}
    if len(revisions) != len(PAGES):
        raise ListError("a Wikipedia list page is missing; it may have been moved or split")
    return revisions


def fetch(http, today):
    films, notes, upcoming, revisions = [], [], [], {}
    for page in PAGES:
        data = http.get_json(API, action="parse", page=page, prop="text|revid", redirects=1,
                             disablelimitreport=1, format="json", formatversion=2)
        if "parse" not in data:
            raise ListError(f"Wikipedia could not render {page!r}")
        data = data["parse"]
        found, more_notes, later = parse(data["text"], data["title"], today)
        if not found:
            raise ListError(f"no films parsed from {page!r}; page layout changed")
        revisions[data["title"]] = data["revid"]
        films += found
        notes += more_notes
        upcoming += later
    films = merge(films, notes)
    use_original_years(http, films, notes)
    return Fetched(films, revisions, min(upcoming, default=None), notes)


def parse(html, page_title, today):
    """Return (released films, notes, dates on which skipped future entries become eligible)."""
    films, notes, upcoming = [], [], []
    page_url = WIKI + _quote(page_title)
    soup = BeautifulSoup(html, "html.parser")
    for junk in soup.select("sup.reference, style, script, [style*='display:none']"):
        junk.decompose()
    headings = {}
    for element in soup.find_all(["h2", "h3", "h4", "table"]):
        if element.name != "table":
            headings = {k: v for k, v in headings.items() if k < element.name}
            headings[element.name] = element
            continue
        if "wikitable" not in element.get("class", []) or "h2" not in headings:
            continue
        section = _text(headings["h2"])
        if SKIP_SECTIONS.search(section):
            continue
        rows = _grid(element)
        header = [_text(cell).casefold() for cell in rows[0]]
        if "title" not in header or "release date" not in header:
            notes.append(f"ignored a table without title/release date columns in {section!r}")
            continue
        nearest = headings[max(headings)]
        heading_year = re.fullmatch(YEAR, _text(nearest))
        section_url = f"{page_url}#{_quote(nearest.get('id') or section)}"
        for row in rows[1:]:
            cells = dict(zip(header, row))
            if "release date" not in cells:
                notes.append(f"skipped malformed row in {section}: {_text(row[0])[:80]}")
                continue
            name, article = _title(cells["title"])
            if not name:
                notes.append(f"skipped a row without a title in {section}")
                continue
            parsed = parse_date(_text(cells["release date"]))
            if not parsed and heading_year:
                parsed = int(heading_year[1]), 0, 0
            if not parsed:
                notes.append(f"skipped {name}: no usable release date")
                continue
            released = _known_released(*parsed)
            if released > today:
                upcoming.append(released)
                if not parsed[2]:
                    notes.append(f"skipped {name}: only known to be due in {parsed[0]}")
                continue
            remarks = _text(cells["notes"]) if "notes" in cells else ""
            original = ORIGINAL_YEAR.search(remarks)
            original = original and int(original[1] or original[2])
            if original and original < parsed[0]:
                parsed = original, 0, 0  # the row's date is that of a 3D re-release
            year, month, day = parsed
            films.append(Film(name, f"{year:04}{month:02}{day:02}" if day else f"{year:04}0000", {
                "type": _type(section, cells, remarks),
                "url": article or section_url,
                "converted": _converted(cells, remarks),
            }, runtime=_minutes(cells), other_names=_other_names(remarks)))
    return films, notes, upcoming


def merge(films, notes):
    """Collapse repeated rows for one film into the one with the earliest date."""
    merged = {}
    for film in films:
        key = film.article or (normalise(film.name), film.year)
        other = merged.setdefault(key, film)
        if other is film:
            continue
        keep, drop = sorted((other, film), key=lambda f: f.release_date)
        merged[key] = keep
        if keep.name != drop.name:
            notes.append(f"merged {drop.name} into {keep.name} (same article)")
    return list(merged.values())


def use_original_years(http, films, notes):
    """Many rows for 3D conversions of older films give only the date of the 3D version. Use
    the year of the film they link to, which must have the same title; a remake is not a
    conversion, and has an article of its own."""
    converted = [f for f in films if f.extra.pop("converted") and f.article]
    years = wikidata.years(http, converted)
    for film in converted:
        found = years.get(film.article)
        # A year close to the row's means that the row's date is a normal release date.
        if found and max(found) < film.year - 1:
            notes.append(f"{film.name}: original year {min(found)} from Wikidata, "
                         f"not {film.release_date}")
            film.release_date = f"{min(found)}0000"


def parse_date(text):
    """Earliest date in a cell as (year, month, day), with 0 for unknown parts, or None."""
    text = text.casefold()
    dates = [(int(y), MONTHS[m], int(d))
             for m, d, y in re.findall(rf"\b{MONTH} (\d{{1,2}}),? {YEAR}\b", text)]
    dates += [(int(y), MONTHS[m], int(d))
              for d, m, y in re.findall(rf"\b(\d{{1,2}}) {MONTH},? {YEAR}\b", text)]
    dates += [(int(y), int(m), int(d))
              for y, m, d in re.findall(rf"\b{YEAR}-(\d\d)-(\d\d)\b", text)]
    dates = [d for d in dates if _is_date(*d)]
    if dates:
        return min(dates)
    if match := re.search(rf"\b{MONTH} {YEAR}\b", text):
        return int(match[2]), MONTHS[match[1]], 0
    if match := re.search(rf"\b{YEAR}\b", text):
        return int(match[1]), 0, 0
    return None


def _is_date(year, month, day):
    try:
        return bool(date(year, month, day))
    except ValueError:
        return False


def _known_released(year, month, day):
    """First day on which a possibly partial date has certainly passed."""
    if day:
        return date(year, month, day)
    if month:
        return date(year + month // 12, month % 12 + 1, 1)
    return date(year + 1, 1, 1)


def _grid(table):
    """Table rows as lists of cells, with rowspan and colspan expanded."""
    rows, carried = [], {}  # carried: column -> (rows left, cell)
    for tr in table.find_all("tr"):
        row, cells = [], iter(tr.find_all(["td", "th"]))
        while True:
            column = len(row)
            if column in carried:
                left, cell = carried.pop(column)
                if left > 1:
                    carried[column] = left - 1, cell
                row.append(cell)
                continue
            cell = next(cells, None)
            if cell is None:
                break
            for _ in range(_span(cell, "colspan")):
                if _span(cell, "rowspan") > 1:
                    carried[len(row)] = _span(cell, "rowspan") - 1, cell
                row.append(cell)
        if row:
            rows.append(row)
    return rows


def _span(cell, name):
    value = cell.get(name, "1")
    return min(int(value), 100) if value.isdigit() and int(value) else 1


def _title(cell):
    """Film name and its article URL ("" if it has no article of its own)."""
    full = _text(cell)
    italic = _text(cell.i) if cell.i else ""
    name = full
    if italic and full.startswith(italic):
        rest = full[len(italic):].strip()
        if re.fullmatch(r"\(.*\)", rest) and normalise(rest) != "3d":
            name = italic  # drops "(a.k.a. ...)" and translations
    name = re.sub(r"\s*\((\d{4} )?film\)$", "", name)
    for link in cell.find_all("a", href=True):
        path = link["href"].removeprefix("https://en.wikipedia.org")
        # The link must be the title itself (not, say, the artist in "Artist: Live in 3D"),
        # and lead to an existing article rather than a section of another one.
        if (path.startswith("/wiki/") and "#" not in path and "new" not in link.get("class", [])
                and normalise(_text(link)) == normalise(name)):
            return name, WIKI + _quote(unquote(path.removeprefix("/wiki/")))
    return name, ""


def _converted(cells, remarks):
    system = _text(cells["camera system"]) if "camera system" in cells else ""
    return bool((MADE_IN_2D.search(system) or CONVERTED.search(remarks))
                and not re.search(r"\bremake\b", remarks, re.I))


def _minutes(cells):
    match = re.match(r"\d+", _text(cells["runtime min"])) if "runtime min" in cells else None
    return int(match[0]) if match else 0


def _other_names(remarks):
    names = []
    for original, text in OTHER_NAMES.findall(remarks):
        # Only "A, B and C" is certainly a list; "A and B" may be one title.
        parts = [text] if original or "," not in text else re.split(r", (?:and )?| and (?=[^,]*$)",
                                                                    text)
        names += [part.strip() for part in parts if part.strip()]
    return names


def _type(section, cells, remarks):
    if re.search(r"\bshort\b", section, re.I):
        return "short"
    if re.search(r"\bfeature\b", section, re.I):
        return "feature"
    if minutes := _minutes(cells):
        return "short" if minutes <= SHORT_MINUTES else "feature"
    return "short" if re.search(r"\bshort\b", remarks, re.I) else "feature"


def _text(node):
    return re.sub(r"\s+", " ", node.get_text()).strip()


def _quote(title):
    return quote(title.replace(" ", "_"), safe="/:,;@!$*()'~.-_")


SOURCE = Source(
    key="3d",
    title="3D Movies",
    description="Feature and short films released in 3D. Newest additions first.",
    extra_fields=["type", "url"],
    stamp=stamp,
    fetch=fetch,
    describe=lambda film: f"{film.name} - {film.extra.get('url', '')}",
)
