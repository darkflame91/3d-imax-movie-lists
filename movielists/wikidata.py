"""TMDB ids for films that have their own Wikipedia article, via Wikidata."""
import json
import re
from collections import defaultdict
from urllib.parse import unquote

from .model import normalise

WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
SPARQL = "https://query.wikidata.org/sparql"
PREFIX = "https://en.wikipedia.org/wiki/"

ITEMS_QUERY = """SELECT ?title ?item WHERE {
  VALUES ?title { %s }
  ?article schema:name ?title ; schema:isPartOf <https://en.wikipedia.org/> ; schema:about ?item .
}"""

# P4947 = TMDB movie id, P577 = publication date, P1476 = title
FACTS_QUERY = """SELECT ?item ?key ?value WHERE {
  VALUES ?item { %s }
  { ?item wdt:P4947 ?value BIND("tmdb" AS ?key) }
  UNION { ?item p:P577/ps:P577 ?date BIND(YEAR(?date) AS ?value) BIND("year" AS ?key) }
  UNION { ?item rdfs:label|skos:altLabel ?value FILTER(LANG(?value) = "en") BIND("name" AS ?key) }
  UNION { ?item wdt:P1476 ?value BIND("name" AS ?key) }
}"""


def lookup(http, films):
    """Return {article url: tmdb id} for the films whose Wikidata item is certainly them."""
    titles = _titles(films)
    items, redirected = _items(http, sorted(set(titles.values())))
    facts = _facts(http, sorted(set(items.values())))
    ids = {}
    for film in films:
        title = titles.get(film.article)
        if title not in items:
            continue
        fact = facts[items[title]]
        if len(fact["tmdb"]) != 1 or not any(abs(y - film.year) <= 1 for y in _years(fact)):
            continue
        # A redirect may lead to a different film's article (a short to its parent feature).
        if title in redirected and not _named(film.name, fact["name"]):
            continue
        ids[film.article] = next(iter(fact["tmdb"]))
    return ids


def years(http, films):
    """Return {article url: publication years} for films whose link leads directly to a film
    (an item with a TMDB id) of the same name."""
    titles = _titles(films)
    items = _direct_items(http, sorted(set(titles.values())))
    facts = _facts(http, sorted(set(items.values())))
    found = {}
    for film in films:
        fact = facts[items.get(titles.get(film.article))]
        if len(fact["tmdb"]) == 1 and _named(film.name, fact["name"]):
            found[film.article] = _years(fact)
    return found


def _titles(films):
    return {f.article: unquote(f.article.removeprefix(PREFIX)).replace("_", " ")
            for f in films if f.article.startswith(PREFIX)}


def _years(fact):
    return [int(y) for y in fact["year"] if y.isdigit()]


def _named(name, known_names):
    """True for one of the known names, also behind a credit as in "James Cameron's Titanic" or
    a series as in "Toy Story Toons: Partysaurus Rex". Spacing is ignored."""
    names = {name, re.sub(r"^[^:]{1,30}?['’]s ", "", name), name.split(": ")[-1]}
    return bool((set(map(_compact, names)) - {""}) & set(map(_compact, known_names)))


def _compact(name):
    return normalise(name).replace(" ", "")


def _items(http, titles):
    """Return ({title: Wikidata item}, titles that are redirects).

    Wikidata knows real articles by title, in bulk. Only the rest, mostly redirects, go to
    Wikipedia's API, which allows about ten requests a minute."""
    items = _direct_items(http, titles)
    redirected = set()
    for batch in _batches([t for t in titles if t not in items], 50):
        query = http.post_json(
            WIKIPEDIA, action="query", prop="pageprops", ppprop="wikibase_item", redirects=1,
            titles="|".join(batch), format="json", formatversion=2).get("query", {})
        normalised = {n["from"]: n["to"] for n in query.get("normalized", [])}
        redirects = {r["from"]: r for r in query.get("redirects", [])}
        pages = {p["title"]: p.get("pageprops", {}).get("wikibase_item")
                 for p in query.get("pages", [])}
        for title in batch:
            target = normalised.get(title, title)
            for _ in range(5):
                if target not in redirects:
                    break
                redirected.add(title)
                redirect = redirects[target]
                # A redirect to a section means the film has no article of its own.
                target = None if redirect.get("tofragment") else redirect["to"]
            if pages.get(target):
                items[title] = pages[target]
    return items, redirected


def _direct_items(http, titles):
    items = {}
    for batch in _batches(titles, 400):
        # A JSON string is also a valid SPARQL string, so titles cannot break the query.
        values = " ".join(json.dumps(title) + "@en" for title in batch)
        for row in _sparql(http, ITEMS_QUERY % values):
            items[row["title"]["value"]] = _item(row)
    return items


def _facts(http, items):
    facts = defaultdict(lambda: defaultdict(set))
    for batch in _batches(items, 400):
        values = " ".join(f"wd:{item}" for item in batch)
        for row in _sparql(http, FACTS_QUERY % values):
            facts[_item(row)][row["key"]["value"]].add(row["value"]["value"])
    return facts


def _sparql(http, query):
    return http.post_json(SPARQL, query=query, format="json")["results"]["bindings"]


def _item(row):
    return row["item"]["value"].rsplit("/", 1)[-1]


def _batches(values, size):
    return [values[i:i + size] for i in range(0, len(values), size)]
