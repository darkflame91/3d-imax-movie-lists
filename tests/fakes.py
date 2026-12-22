"""In-memory stand-ins for TMDB, Wikipedia and Wikidata."""
import re

from movielists.model import Film, ListError, normalise
from movielists.tmdb import Tmdb


def movie(movie_id, title, released, runtime=100, original=None, also=(), votes=0):
    return {"id": movie_id, "title": title, "original_title": original or title,
            "release_date": released, "runtime": runtime, "vote_count": votes,
            "alternative_titles": {"titles": [{"title": t} for t in also]},
            "translations": {"translations": [{"data": {"title": ""}}]}}


class FakeTmdb(Tmdb):
    """The real client on top of a fake server, so the client's list handling is tested too."""

    def __init__(self, *movies):
        super().__init__("read", "access")
        self.movies = {m["id"]: m for m in movies}
        self.lists = {}  # list id -> movie ids, first added first
        self.calls = []
        self.shuffle = None  # f(ids) -> ids, applied to every request that adds movies
        self.honour_sort = True
        self.fail_adding = None

    def shown(self, list_id=1):
        return self.lists[list_id][::-1]

    def _call(self, method, path, token=None, missing_ok=False, repeatable=True, params=None,
              json=None):
        self.calls.append((method, path))
        if path.startswith("/3/movie/"):
            return self.movies.get(int(path.split("/")[-1]))
        if path == "/3/search/movie":
            words = normalise(params["query"]).split()
            return {"total_pages": 1, "results": [
                m for m in self.movies.values()
                if params["primary_release_year"] in (None, int(m["release_date"][:4]))
                and any(w in normalise(" ".join(self._titles(m))) for w in words)]}
        if path == "/4/list":
            new = len(self.lists) + 1
            self.lists[new] = []
            return {"id": new}
        items = self.lists[int(re.match(r"/4/list/(\d+)", path)[1])]
        if path.endswith("/clear"):
            items.clear()
        elif path.endswith("/item_status"):
            return {} if int(params["media_id"]) in items else None
        elif path.endswith("/items"):
            return self._items(method, items, [i["media_id"] for i in json["items"]])
        elif method == "GET":
            order = items[::-1] if self.honour_sort else items
            start = (params["page"] - 1) * 2
            return {"total_pages": max(1, -(-len(order) // 2)),
                    "results": [{"id": i} for i in order[start:start + 2]]}
        return {}

    @staticmethod
    def _titles(m):
        return [m["title"], m["original_title"],
                *(t["title"] for t in m["alternative_titles"]["titles"])]

    def _items(self, method, items, ids):
        if self.shuffle and method == "POST":
            ids = self.shuffle(ids)
        results = []
        for i in ids:
            if i == self.fail_adding:
                raise ListError("TMDB is down")
            ok = (i in self.movies and i not in items) if method == "POST" else i in items
            if ok:
                items.append(i) if method == "POST" else items.remove(i)
            results.append({"media_type": "movie", "media_id": i, "success": ok})
        return {"success": True, "results": results}


class FakeWiki:
    """Answers the Wikipedia and Wikidata queries made by movielists.wikidata.

    articles: {title: (tmdb ids, years, names)}; redirects: {title: (target, fragment)}"""

    def __init__(self, articles=None, redirects=None):
        self.articles, self.redirects = articles or {}, redirects or {}

    def post_json(self, url, **data):
        if "wikidata" in url:
            query = data["query"]
            rows = []
            for title, facts in self.articles.items():
                item = {"value": f"http://www.wikidata.org/entity/Q{list(self.articles).index(title)}"}
                if f'"{title}"@en' in query:
                    rows.append({"title": {"value": title}, "item": item})
                elif re.search(rf"wd:Q{list(self.articles).index(title)}\b", query):
                    rows += [{"item": item, "key": {"value": key}, "value": {"value": str(v)}}
                             for key, values in zip(("tmdb", "year", "name"), facts)
                             for v in values]
            return {"results": {"bindings": rows}}
        redirects, pages = [], []
        for title in data["titles"].split("|"):
            target, fragment = self.redirects.get(title, (title, None))
            if target != title:
                redirects.append({"from": title, "to": target}
                                 | ({"tofragment": fragment} if fragment else {}))
            if target in self.articles:
                item = f"Q{list(self.articles).index(target)}"
                pages.append({"title": target, "pageprops": {"wikibase_item": item}})
        return {"query": {"redirects": redirects, "pages": pages}}


def film(name, released, kind="feature", article=None, runtime=0, other_names=()):
    url = f"https://en.wikipedia.org/wiki/{article}" if article else "https://list#section"
    return Film(name, released, {"type": kind, "url": url}, runtime=runtime,
                other_names=list(other_names))
