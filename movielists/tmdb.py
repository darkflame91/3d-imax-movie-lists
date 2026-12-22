"""TMDB client: v3 search and movie details, v4 lists."""
import os
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations

from .http import WORKERS, Http
from .model import ListError

API = "https://api.themoviedb.org"
PER_SECOND = 35  # TMDB documents a ceiling of roughly 40
SORT_NEWEST_ADDED_FIRST = "original_order.desc"
# TMDB keeps the order of the movies within one request (seen with 61), but shuffles those of
# requests made within the same second. Hence bulk requests, with a pause between them.
BATCH = 50
PAUSE = 2
MAX_MISORDERED = 0.1  # of all pairs of movies; 0.5 is a random order, 1 a reversed one


class Tmdb:
    def __init__(self, read_token, access_token):
        self.http = Http(per_second=PER_SECOND)
        self._read = read_token
        self._access = access_token

    @classmethod
    def from_env(cls):
        names = ("TMDB_READ_TOKEN", "TMDB_ACCESS_TOKEN")
        values = [os.environ.get(name, "").strip() for name in names]
        missing = [name for name, value in zip(names, values) if not value]
        if missing:
            raise ListError(f"{' and '.join(missing)} not set (.env locally, repository "
                            "secrets on GitHub)")
        return cls(*values)

    def _call(self, method, path, token=None, missing_ok=False, repeatable=True, **kwargs):
        response = self.http.request(
            method, API + path, repeatable=repeatable,
            headers={"Authorization": f"Bearer {token or self._access}"}, **kwargs)
        if response.status_code == 404 and missing_ok:
            return None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code not in (200, 201) or body.get("success") is False:
            raise ListError(f"TMDB {method} {path}: HTTP {response.status_code} "
                            f"{body.get('status_message', '')}".strip())
        return body

    # --- movies ---

    def movie(self, movie_id):
        """Movie details, or None if TMDB has no such movie."""
        return self._call("GET", f"/3/movie/{movie_id}", self._read, missing_ok=True)

    def details(self, movie_id):
        """Movie details with, under "names", every title that TMDB knows for the movie."""
        movie = self._call("GET", f"/3/movie/{movie_id}", self._read, missing_ok=True, params={
            "append_to_response": "alternative_titles,translations"})
        if movie is None:
            return None
        names = [movie.get("title"), movie.get("original_title")]
        names += [t["title"] for t in movie["alternative_titles"]["titles"]]
        names += [t["data"].get("title") for t in movie["translations"]["translations"]]
        return movie | {"names": {name for name in names if name}}

    def search(self, title, year=None):
        """Search results, if a year is given only those whose primary release was in it."""
        results = []
        for page in (1, 2, 3):
            body = self._call("GET", "/3/search/movie", self._read, params={
                "query": title, "primary_release_year": year, "page": page})
            results += body["results"]
            if page >= body["total_pages"]:
                break
        return results

    # --- lists ---

    def create_list(self, name, description):
        # Not repeated after a network error, which could leave a second, orphaned list.
        body = self._call("POST", "/4/list", repeatable=False, json={
            "name": name, "description": description, "public": True, "iso_639_1": "en",
            "iso_3166_1": "US"})
        return body["id"]

    def configure_list(self, list_id, name, description):
        self._call("PUT", f"/4/list/{list_id}", json={
            "name": name, "description": description, "public": True,
            "sort_by": SORT_NEWEST_ADDED_FIRST})

    def clear(self, list_id):
        self._call("GET", f"/4/list/{list_id}/clear")

    def add(self, list_id, movie_ids):
        """Append movies in the given order."""
        self._change("POST", list_id, movie_ids, present=True)

    def remove(self, list_id, movie_ids):
        self._change("DELETE", list_id, movie_ids, present=False)

    def _change(self, method, list_id, movie_ids, present):
        rejected = []
        for start in range(0, len(movie_ids), BATCH):
            if start:
                time.sleep(PAUSE)
            ids = movie_ids[start:start + BATCH]
            body = self._call(method, f"/4/list/{list_id}/items", json={
                "items": [{"media_type": "movie", "media_id": int(i)} for i in ids]})
            done = {str(r["media_id"]) for r in body.get("results", []) if r.get("success")}
            # A failed item is harmless if the list already is as we want it.
            rejected += [i for i in ids if i not in done and self.has(list_id, i) != present]
        if rejected:
            verb = "add" if present else "remove"
            raise ListError(f"TMDB refused to {verb} movie ids {', '.join(rejected)}")

    def has(self, list_id, movie_id):
        return self._call("GET", f"/4/list/{list_id}/item_status", missing_ok=True, params={
            "media_id": movie_id, "media_type": "movie"}) is not None

    def list_ids(self, list_id):
        """Movie ids in the order the list displays them."""
        fresh = time.time_ns()  # makes the URLs unique, so that no cache can answer for them

        def page(number):
            return self._call("GET", f"/4/list/{list_id}", params={"page": number, "_": fresh})
        first = page(1)
        with ThreadPoolExecutor(WORKERS) as pool:
            rest = list(pool.map(page, range(2, first["total_pages"] + 1)))
        return [str(item["id"]) for body in [first, *rest] for item in body["results"]]

    def fill(self, list_id, newest_first):
        """Replace the list's contents and check them by reading the list back.

        Returns a warning if the movies are slightly out of order, else "". Raises ListError if
        the list has the wrong movies or hardly any order."""
        self.clear(list_id)
        self.add(list_id, newest_first[::-1])  # the last one added shows first
        for attempt in range(3):
            if attempt:
                time.sleep(5)  # the read side may lag behind the writes
            shown = self.list_ids(list_id)
            if shown == newest_first:
                return ""
        return self._judge(list_id, newest_first, list(dict.fromkeys(shown)))

    def _judge(self, list_id, expected, shown):
        foreign = set(shown) - set(expected)
        if foreign:
            raise ListError(f"TMDB list {list_id} still shows {len(foreign)} movies that were "
                            "cleared from it, or were added by someone else")
        missing = [i for i in expected if i not in set(shown)]
        if len(missing) > 20 or not all(self.has(list_id, i) for i in missing):
            raise ListError(f"{len(missing)} movies are missing from TMDB list {list_id}")
        if missing:
            print(f"  note: TMDB accepted but does not display: {', '.join(missing)}")
        place = {i: n for n, i in enumerate(i for i in expected if i not in missing)}
        places = [place[i] for i in shown]
        off = [abs(n - p) for n, p in enumerate(places) if n != p]
        if not off:
            return ""
        problem = (f"{len(off)} of {len(shown)} movies on TMDB list {list_id} are out of order, "
                   f"by at most {max(off)} places")
        pairs = len(shown) * (len(shown) - 1) / 2
        if sum(a > b for a, b in combinations(places, 2)) > MAX_MISORDERED * pairs:
            raise ListError(problem)
        return problem
