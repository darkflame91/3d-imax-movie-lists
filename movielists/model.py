"""Shared data types and title normalisation."""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

NOTFOUND = "notfound"


class ListError(Exception):
    """An expected, reportable failure (source unreachable, TMDB refused, bad config)."""


@dataclass
class Film:
    name: str
    release_date: str  # yyyymmdd, or yyyy0000 when the source has no month/day
    extra: dict = field(default_factory=dict)  # list-specific CSV columns
    tmdb_id: str = NOTFOUND
    # TMDB's own release date (yyyymmdd). Never saved; only orders films within a year.
    tmdb_date: str = ""
    # Hints for the search, where the source has them. Never saved.
    runtime: int = 0  # minutes
    other_names: list = field(default_factory=list)

    @property
    def year(self):
        return int(self.release_date[:4])

    @property
    def article(self):
        """URL of the film's own page, or "". A url with a #fragment is only a pointer to
        the section of the source page that lists the film."""
        url = self.extra.get("url", "")
        return "" if "#" in url else url

    @property
    def found(self):
        return self.tmdb_id != NOTFOUND

    @property
    def sort_key(self):
        """Release date; films with only a year are placed within it by TMDB's date."""
        if not self.release_date.endswith("0000") or not self.tmdb_date:
            return self.release_date
        year = self.release_date[:4]
        return min(max(self.tmdb_date, year + "0000"), year + "1231")


@dataclass
class Fetched:
    """Everything a source returned in one parse."""
    films: list
    stamp: object  # JSON value identifying the source version that was parsed
    next_release: date | None = None  # when the next not-yet-released entry becomes eligible
    notes: list = field(default_factory=list)


@dataclass
class Source:
    """One list. To add a list, define one of these and register it in sources/__init__.py."""
    key: str  # CSV file name and the key used in state.json, lists.json and overrides.csv
    title: str  # TMDB list name
    description: str
    extra_fields: list  # CSV columns after name, tmdb_id, release_date
    stamp: object  # f(http) -> JSON value; a cheap check that changes when the source does
    fetch: object  # f(http, today) -> Fetched
    describe: object  # f(film) -> str, used when printing notfound entries


def normalise(title):
    """Fold case, accents and punctuation so only real title differences remain."""
    text = unicodedata.normalize("NFKD", title).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("&", " and ")
    text = re.sub(r"['’‘`´.]", "", text)
    text = re.sub(r"[\W_]+", " ", text).strip()
    return re.sub(r"\b(\d) d\b", r"\1d", text)  # 3-D == 3D


def newest_first(films):
    return sorted(films, key=lambda f: f.sort_key, reverse=True)
