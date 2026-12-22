"""IMAX / open-matte films, from the two tables of a videofileblog.com post."""
import re

from bs4 import BeautifulSoup

from ..model import Fetched, Film, ListError, Source, normalise

API = ("https://public-api.wordpress.com/rest/v1.1/sites/videofileblogcom.wordpress.com"
       "/posts/slug:imax-variable-aspect-ratio-movies")
PLATFORMS = ("blu-ray", "3d blu-ray", "4k ultra hd blu-ray", "streaming")


def stamp(http):
    return http.get_json(API, fields="modified")["modified"]


def fetch(http, today):
    post = http.get_json(API, fields="modified,content")
    films, notes = parse(post["content"], today)
    return Fetched(films, post["modified"], notes=notes)


def parse(html, today):
    """A film qualifies if any platform column says VAR or Open-Matte."""
    films, notes, tables = {}, [], 0
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        rows = [[_text(cell) for cell in row.find_all(["th", "td"])]
                for row in table.find_all("tr")]
        header = [cell.casefold() for cell in rows[0]] if rows else []
        year_column = next((i for i, h in enumerate(header) if h.startswith("year")), None)
        if "title" not in header or year_column is None:
            continue
        missing = [p for p in PLATFORMS if p not in header]
        if missing:
            raise ListError(f"IMAX table has no {', '.join(missing)} column; page layout changed")
        tables += 1
        columns = [header.index(p) for p in PLATFORMS]
        for row in rows[1:]:
            if len(row) != len(header):
                notes.append(f"skipped malformed row: {' | '.join(row)[:100]}")
                continue
            cells = " ".join(row[i] for i in columns)
            formats = {label for label, pattern in
                       (("VAR", r"\bVAR\b"), ("Open-Matte", r"\bopen[\s-]*matte\b"))
                       if re.search(pattern, cells, re.I)}
            if not formats:
                continue
            name, year = row[header.index("title")], row[year_column]
            if not name or not re.fullmatch(r"\d{4}", year) or int(year) > today.year:
                notes.append(f"skipped {name or '(no title)'}: unusable year {year!r}")
                continue
            film = films.setdefault((normalise(name), year), Film(name, year + "0000"))
            formats |= film.extra.get("formats", set())
            film.extra["formats"] = formats
    if tables < 2:
        raise ListError(f"expected 2 IMAX tables, found {tables}; page layout changed")
    for film in films.values():
        formats = film.extra.pop("formats")
        film.extra["format"] = "both" if len(formats) == 2 else formats.pop()
    return list(films.values()), notes


def _text(cell):
    text = re.sub(r"\s+", " ", cell.get_text(" ")).strip()
    return re.sub(r" ([:,!?])", r"\1", text)


SOURCE = Source(
    key="imax",
    title="IMAX & Open-Matte Movies",
    description="Films with an IMAX variable aspect ratio or open-matte presentation on "
                "Blu-ray or streaming. Newest additions first.",
    extra_fields=["format"],
    stamp=stamp,
    fetch=fetch,
    describe=lambda film: f"{film.name} ({film.year})",
)
