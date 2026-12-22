"""Files kept in the repository: CSV lists, state, TMDB list ids and overrides."""
import csv
import io
import json
import os
from pathlib import Path

from .model import NOTFOUND, Film, ListError

ROOT = Path(__file__).resolve().parent.parent
CORE = ["name", "tmdb_id", "release_date"]
OVERRIDE_FIELDS = ["list", "name", "year", "url", "tmdb_id"]


class Store:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.state = self._read_json("state.json")
        self.list_ids = self._read_json("lists.json")

    def csv_path(self, source):
        return self.root / "movie-lists" / f"{source.key}.csv"

    def load_films(self, source):
        with open(self.csv_path(source), encoding="utf-8", newline="") as file:
            return [Film(row["name"], row["release_date"],
                         {field: row[field] for field in source.extra_fields}, row["tmdb_id"])
                    for row in csv.DictReader(file)]

    def save_films(self, source, films, path=None):
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(CORE + source.extra_fields)
        for film in films:
            writer.writerow([film.name, film.tmdb_id, film.release_date]
                            + [film.extra.get(field, "") for field in source.extra_fields])
        write_atomic(path or self.csv_path(source), out.getvalue())

    def save_state(self):
        self._write_json("state.json", self.state)

    def save_list_ids(self):
        self._write_json("lists.json", self.list_ids)

    def load_overrides(self):
        path = self.root / "overrides.csv"
        if not path.exists():
            return []
        with open(path, encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != OVERRIDE_FIELDS:
                raise ListError(f"overrides.csv must have the columns {','.join(OVERRIDE_FIELDS)}")
            rows = [{k: (row[k] or "").strip() for k in OVERRIDE_FIELDS} for row in reader]
        for number, row in enumerate(rows, 2):
            if not (row["tmdb_id"] == NOTFOUND or row["tmdb_id"].isdigit()):
                raise ListError(f"overrides.csv line {number}: tmdb_id must be a number or notfound")
            if not (row["url"] or (row["name"] and row["year"])):
                raise ListError(f"overrides.csv line {number}: give a url, or a name and year")
        return rows

    def _read_json(self, name):
        path = self.root / name
        return json.loads(path.read_text("utf-8")) if path.exists() else {}

    def _write_json(self, name, value):
        write_atomic(self.root / name, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)
