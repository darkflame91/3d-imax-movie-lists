"""Find each film's TMDB id. Strict on purpose: an uncertain match is a notfound."""
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import unquote

from . import wikidata
from .http import WORKERS
from .model import NOTFOUND, ListError, normalise

SHORT_MAX_MINUTES = 60
CANDIDATES = 10  # how many search results to look at when none has the title we want
FORMAT = re.compile(r"\s*\([^()]*\)$|\b(in )?[34]-?D\b|\bIMAX\b", re.I)
ARTICLE = re.compile(r"\b(the|a|an)\b ?")
EDITION = re.compile(r"\b(edition|encore|cut|remastered|re-?release)$", re.I)


def find_override(overrides, key, film):
    """The tmdb_id (or "notfound") the user fixed for this film, or None."""
    for row in overrides:
        if row["list"] != key or not (row["url"] or row["name"]):
            continue
        if row["url"] and unquote(row["url"]) != unquote(film.article):
            continue
        if row["name"] and normalise(row["name"]) != normalise(film.name):
            continue
        if row["year"] and row["year"] != str(film.year):
            continue
        return row["tmdb_id"]
    return None


def resolve(films, key, overrides, http, tmdb):
    """Set tmdb_id and tmdb_date on every film. Returns a count per matching method.

    With tmdb=None (dry run) nothing is checked against or searched on TMDB."""
    fixed = {id(f): find_override(overrides, key, f) for f in films}
    articles = wikidata.lookup(http, [f for f in films if fixed[id(f)] is None and f.article])

    def one(film):
        film.tmdb_id, film.tmdb_date = NOTFOUND, ""
        override = fixed[id(film)]
        if override == NOTFOUND:
            return "forced notfound"
        candidate = override or articles.get(film.article)
        if tmdb is None:
            film.tmdb_id = candidate or NOTFOUND
            return "override" if override else "wikidata" if candidate else "unresolved"
        if candidate:
            movie = tmdb.movie(candidate)
            if override and not movie:
                raise ListError(f"overrides.csv: TMDB has no movie {override} ({film.name})")
            if movie and (override or _plausible(film, movie)):
                _accept(film, movie)
                return "override" if override else "wikidata"
        movie = _search(film, tmdb)
        if movie:
            _accept(film, movie)
            return "search"
        return NOTFOUND

    with ThreadPoolExecutor(WORKERS) as pool:
        return Counter(pool.map(one, films))


def merge_order(film):
    """Of films with the same id the first one in this order stays: the oldest, but rather the
    film itself than an edition of it."""
    return film.year, bool(EDITION.search(film.name)), film.release_date


def _accept(film, movie):
    film.tmdb_id = str(movie["id"])
    film.tmdb_date = (movie.get("release_date") or "").replace("-", "")


def _same_title(film, movie):
    wanted = normalise(film.name)
    return bool(wanted) and wanted in (normalise(movie.get("title") or ""),
                                       normalise(movie.get("original_title") or ""))


def _year(movie):
    return int((movie.get("release_date") or "0")[:4])


def _plausible(film, movie):
    """Guards against a wrong id in Wikidata."""
    return abs(_year(movie) - film.year) <= 1 or _same_title(film, movie)


def _search(film, tmdb):
    """The one movie that is certainly this film: by its exact title in the same year, or else
    within a year of it, or else by another title."""
    for years in ((film.year,), (film.year - 1, film.year + 1)):
        matches = {m["id"]: m for year in years for m in tmdb.search(film.name, year)
                   if _same_title(film, m) and _year(m) == year}
        # An obscure film can share the title, so what contradicts is left out. A lone match has
        # to be further off for that, as runtimes are not always right.
        limits = (10, 0.5) if len(matches) == 1 else (3, 0.2)
        left = [m for m in map(tmdb.movie, matches) if m and not _over_a_year_apart(film, m)
                and _runtime_agrees(film, m, *limits) is not False]
        if left:
            return _only(left) or _dominant(left)
        if matches:
            break
    return _search_other_titles(film, tmdb)


def _search_other_titles(film, tmdb):
    """The one movie that TMDB also knows by the film's title or by another title the source
    gives. Titles that merely resemble each other need the same year and more evidence."""
    wanted = {normalise(name) for name in (film.name, *film.other_names)} - {""}
    edition = EDITION.search(film.name)
    queries = dict.fromkeys((film.name, _plain(film.name), _loose(film.name), *film.other_names))
    searches = [(q, year) for year in (film.year, film.year - 1, film.year + 1) for q in queries]
    if edition:  # usually only another title of the original film, which may be much older
        searches.append((film.name, None))
    ids = dict.fromkeys(m["id"] for query, year in searches if query
                        for m in tmdb.search(query, year)[:CANDIDATES])
    matches = []
    for movie in filter(None, map(tmdb.details, ids)):
        runtime, year = _runtime_agrees(film, movie), _year(movie)
        confirmed = runtime or _same_day(film, movie)
        if not year or year > film.year + 1 or runtime is False:
            continue
        names = set(map(normalise, movie["names"]))
        if (wanted & names and (year == film.year or (confirmed and year >= film.year - 1))
                or edition and normalise(film.name) in names and not _same_title(film, movie)
                or year == film.year and confirmed
                and _loose(film.name) in set(map(_loose, movie["names"])) - {""}):
            matches.append(movie)
    movie = _only([m for m in matches if _year(m) == film.year] or matches)
    if movie and edition and _year(movie) < film.year:
        film.release_date = f"{_year(movie)}0000"  # as for any re-release
    return movie


def _only(movies):
    return movies[0] if len(movies) == 1 else None


def _dominant(movies):
    """The one that nearly everybody means, if there is one."""
    first, second = sorted(movies, key=_votes, reverse=True)[:2]
    return first if _votes(first) >= max(50, 5 * _votes(second)) else None


def _votes(movie):
    return movie.get("vote_count") or 0


def _runtime_agrees(film, movie, minutes=3, share=0.2):
    """Whether the runtimes differ by no more than so many minutes or that share of the longer
    one. None if that cannot be told."""
    ours, theirs = film.runtime, movie.get("runtime") or 0
    if ours and theirs:
        return abs(ours - theirs) <= max(minutes, share * max(ours, theirs))
    return False if film.extra.get("type") == "short" and theirs > SHORT_MAX_MINUTES else None


def _over_a_year_apart(film, movie):
    try:
        apart = date.fromisoformat(film.release_date) - date.fromisoformat(movie["release_date"])
    except ValueError:  # only a year is known
        return False
    return abs(apart.days) > 366


def _same_day(film, movie):
    return (movie.get("release_date") or "").replace("-", "") == film.release_date


def _plain(title):
    """The title without format or bracketed addition: "Rescue 3D", "Pehchaan 3D (Identity)"."""
    return re.sub(r"\s+", " ", FORMAT.sub("", FORMAT.sub("", title))).strip(" -–:")


def _loose(title):
    return ARTICLE.sub("", normalise(_plain(title))).strip()
