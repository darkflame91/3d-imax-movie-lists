# 3D and IMAX movie lists

Keeps two lists of films, as CSV files here and as public lists on [TMDB](https://www.themoviedb.org):

| List | Contents | Source |
|------|----------|--------|
| [`3d.csv`](movie-lists/3d.csv) | Feature and short films released in 3D | Wikipedia: 3D films [1914–2004](https://en.wikipedia.org/wiki/List_of_3D_films_(1914%E2%80%932004)) and [2005–present](https://en.wikipedia.org/wiki/List_of_3D_films_(2005%E2%80%93present)) |
| [`imax.csv`](movie-lists/imax.csv) | Films with a variable-aspect-ratio or open-matte version on Blu-ray or streaming | [videofileblog.com](https://videofileblog.com/2022/08/31/imax-variable-aspect-ratio-movies/) |

- `initlists.py` rebuilds everything: CSVs from the sources, TMDB lists cleared and refilled, newest release first.
- `updatelists.py` checks whether a source changed and adds what is new to the top, whatever its release date. Films that disappear from a source are reported but kept.

`release_date` is `yyyymmdd`, or `yyyy0000` when the source gives only a year. For a 3D re-release it is the year of the original release, as stated by the source or by the linked film's Wikidata entry. An edition or re-release under a title of its own ("Avengers: Endgame Encore") counts as the original film if TMDB lists that title for it.

A `tmdb_id` of `notfound` means no certain match; such films are not on the TMDB list, and are looked up again weekly. Missing short films are recorded in the CSV but not printed or alerted.

## How films are matched

1. The TMDB id in Wikidata, if the film has a Wikipedia article.
2. Otherwise a TMDB search for the exact title in the same year, or else within a year of it. Among namesakes the runtime decides, or else one having at least 5 times the votes of any other (and 50 or more).
3. Otherwise a movie that TMDB lists under this title, or under one from Wikipedia's notes, as an alternative or translated title. A difference like "3D", "(…)" or "The" is only accepted if the runtime or the exact release date agrees.

Anything less certain stays `notfound`.

## Setup

1. Install: `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt`
2. `cp .env.example .env` and set `TMDB_READ_TOKEN` to the *API Read Access Token* from your [TMDB API settings](https://www.themoviedb.org/settings/api).
3. Set `TMDB_ACCESS_TOKEN` in `.env` to your v4 *user* access token, which is what allows list changes (the Read Access Token cannot). If you don't have one, `.venv/bin/python tmdb_auth.py` gets it after you approve access in the browser, and adds it to `.env`.
4. `.venv/bin/python initlists.py` creates and fills the lists.
   To preview the CSVs first, without a token or any change: `initlists.py --dry-run /some/dir`.
5. Commit `movie-lists/`, `lists.json` and `state.json`, and push to `main`.
6. Store both tokens as repository secrets:
   `gh secret set TMDB_READ_TOKEN` and `gh secret set TMDB_ACCESS_TOKEN` (each prompts for the value).

## On GitHub

- **Update lists** runs daily, and on demand.
- **Rebuild lists from scratch** runs only on demand, after typing `rebuild`.

Manual runs do nothing unless started by the repository owner. If a run fails, cannot reach a source, or finds a new film it cannot match, it opens an issue assigned to the owner, or comments on the alert that is still open. Close the issue once dealt with.

## Fixing matches

Add a line to `overrides.csv`; the next update applies it, and moves the corrected film to the top.

```csv
list,name,year,url,tmdb_id
3d,,,https://en.wikipedia.org/wiki/Predator_(film),106
imax,Some Film,2016,,12345
3d,Wrongly Matched Film,1953,,notfound
```

Give a `url` (the film's own article, as in the CSV) or a `name` and `year` (of `release_date`). `notfound` rejects a match. Quote names that contain commas.

## Adding a list

1. Add a module to `movielists/sources/` that defines a `Source` (see `model.py`): a cheap `stamp` that changes when the source does, and a `fetch` that returns the films.
2. Register it in `movielists/sources/__init__.py`.
3. `initlists.py --list <key>` creates and fills only that list.

## Notes

- Tests: `.venv/bin/python -m pytest`
- If you delete a list on TMDB, remove its id from `lists.json` and run `initlists.py --list <key>`.
- TMDB shuffles movies that are added by separate requests within the same second, so they are added 50 per request with a pause in between. If an init still ends with a slightly different order it only warns; with wrong movies or hardly any order it fails.
- If an init stops halfway, updates refuse to run for that list until init succeeds.

This product uses the TMDB API but is not endorsed or certified by TMDB.
