"""The init and update operations, independent of any particular source."""
import traceback
from datetime import date, timedelta
from pathlib import Path

from .matching import find_override, merge_order, resolve
from .model import ListError, newest_first, normalise
from .report import one_line

RETRY_NOTFOUND = timedelta(days=7)
SHRINK_LIMIT = 0.9


class Pipeline:
    def __init__(self, store, http, tmdb, report, today):
        self.store, self.http, self.tmdb = store, http, tmdb
        self.report, self.today = report, today
        self.overrides = store.load_overrides()

    # --- init ---

    def init(self, sources):
        """Rebuild lists from scratch. Nothing is erased until a list is fully resolved."""
        ready = []
        for source in sources:
            with self._guard(source):
                ready.append((source, *self._build(source)))
        for source, fetched, films in ready:
            with self._guard(source):
                self._publish(source, fetched, films)

    def dry_run(self, sources, directory):
        """Like init, but touches neither TMDB nor the repository's files."""
        for source in sources:
            with self._guard(source):
                _, films = self._build(source)
                print(f"[{source.key}] dry run: these were not searched for on TMDB yet")
                path = Path(directory) / f"{source.key}.csv"
                self.store.save_films(source, films, path)
                print(f"[{source.key}] wrote {path}")

    def _build(self, source):
        print(f"[{source.key}] reading source", flush=True)
        fetched = self._fetch(source)
        methods = resolve(fetched.films, source.key, self.overrides, self.http, self.tmdb)
        films, seen = [], {}
        for film in sorted(fetched.films, key=merge_order):
            if film.found:
                if film.tmdb_id in seen:
                    print(f"  merged {film.name} into {seen[film.tmdb_id].name} (same TMDB id)")
                    continue
                seen[film.tmdb_id] = film
            films.append(film)
        films = newest_first(films)
        print(f"[{source.key}] {len(films)} films; matched by: "
              + ", ".join(f"{name} {count}" for name, count in sorted(methods.items())))
        self._print_notfound(source, films)
        return fetched, films

    def _publish(self, source, fetched, films):
        store, key = self.store, source.key
        if not store.list_ids.get(key):
            store.list_ids[key] = self.tmdb.create_list(source.title, source.description)
            store.save_list_ids()  # at once, so that a later failure cannot orphan the list
        list_id = store.list_ids[key]
        # Without a state entry update refuses to run, so a half-filled list goes noticed.
        store.state.pop(key, None)
        store.save_state()
        self.tmdb.configure_list(list_id, source.title, source.description)
        ids = [f.tmdb_id for f in films if f.found]
        print(f"[{key}] filling TMDB list {list_id} with {len(ids)} movies", flush=True)
        warning = self.tmdb.fill(list_id, ids)
        if warning:
            self.report.warning(f"{key}: {warning}")
        store.save_films(source, films)
        store.state[key] = {"notfound_checked": self.today.isoformat()} | self._seen(fetched)
        store.save_state()
        print(f"[{key}] done: https://www.themoviedb.org/list/{list_id}", flush=True)

    # --- update ---

    def update(self, sources):
        for source in sources:
            with self._guard(source):
                self._update(source)

    def _update(self, source):
        key, state = source.key, self.store.state.get(source.key)
        list_id = self.store.list_ids.get(key)
        if not state or not list_id:
            raise ListError("list is not initialised, or its last init did not finish; "
                            "run initlists.py")
        films = self.store.load_films(source)
        fixes = [f for f in films
                 if find_override(self.overrides, key, f) not in (None, f.tmdb_id)]
        due = state["next_release"] and state["next_release"] <= self.today.isoformat()
        waiting = [f for f in films if not f.found and f not in fixes
                   and find_override(self.overrides, key, f) is None]
        last_check = date.fromisoformat(state["notfound_checked"])
        retry = waiting if self.today - last_check >= RETRY_NOTFOUND else []
        # A retry also needs what the CSV does not hold: runtimes and other titles.
        parse = bool(due or retry) or source.stamp(self.http) != state["stamp"]
        if not (parse or fixes):
            print(f"[{key}] no changes")
            self._print_notfound(source, films)
            return

        fetched, fresh, dropped = None, [], []
        if parse:
            fetched = self._fetch(source)
            fresh, dropped = reconcile(films, fetched.films)
        changed = fixes + retry + fresh
        before = {f.tmdb_id for f in films if f.found}
        old_ids = {id(f): f.tmdb_id for f in changed}
        resolve(changed, key, self.overrides, self.http, self.tmdb)

        # Anything that has just gained an id goes to the front, as do new notfound rows.
        changed_ids = {id(f) for f in changed}
        rows = [f for f in films if id(f) not in changed_ids or not f.found]
        known = {f.tmdb_id: f for f in rows if f.found}
        front, new_notfound = [], []
        for film in sorted(changed, key=merge_order):
            is_new = any(film is f for f in fresh)
            if film.found and film.tmdb_id in known:
                same = known[film.tmdb_id]
                if any(same is f for f in dropped):  # renamed or redated in the source
                    dropped = [f for f in dropped if f is not same]
                    _refresh(same, film)
                print(f"  {film.name} ({film.year}) is already listed as {same.name}")
            elif film.found:
                known[film.tmdb_id] = film
                front.append(film)
            elif is_new:
                front.append(film)
                new_notfound.append(film)
        front = newest_first(front)
        rows = front + rows

        after = {f.tmdb_id for f in rows if f.found}
        removed = sorted(before - after)
        added = [f.tmdb_id for f in front if f.found]
        # Files are only saved once TMDB is up to date, so a failed run is simply repeated.
        if removed:
            self.tmdb.remove(list_id, removed)
        if added:
            self.tmdb.add(list_id, added[::-1])  # the last one added shows first
        self.store.save_films(source, rows)
        if fetched:
            state |= self._seen(fetched)
        if retry:
            state["notfound_checked"] = self.today.isoformat()
        self.store.save_state()

        for film in front:
            if film.found:
                was = old_ids[id(film)]
                how = "added" if any(film is f for f in fresh) else f"resolved (was {was})"
                print(f"  {how}: {film.name} ({film.year}) -> {film.tmdb_id}")
        for movie_id in removed:
            print(f"  removed from TMDB list by override: {movie_id}")
        for film in dropped:
            print(f"  no longer in the source, kept: {source.describe(film)}")
        print(f"[{key}] {len(added)} added, {len(removed)} removed, {len(rows)} films in total")
        forced = [f for f in new_notfound if find_override(self.overrides, key, f)]
        new_notfound = [f for f in new_notfound if f not in forced]
        self.report.new_notfound += [f"{key}: {source.describe(f)}" for f in new_notfound
                                     if _reportable(f)]
        self._print_notfound(source, rows, new_notfound)

    # --- shared ---

    def _fetch(self, source):
        fetched = source.fetch(self.http, self.today)
        if not fetched.films:
            raise ListError("the source parsed to zero films")
        for note in fetched.notes:
            print(f"  {one_line(note)}")
        previous = self.store.state.get(source.key, {}).get("parsed", 0)
        if len(fetched.films) < previous * SHRINK_LIMIT:
            self.report.warning(f"{source.key}: source shrank from {previous} to "
                                f"{len(fetched.films)} films; check it")
        return fetched

    @staticmethod
    def _seen(fetched):
        return {"stamp": fetched.stamp, "parsed": len(fetched.films),
                "next_release": fetched.next_release and fetched.next_release.isoformat()}

    @staticmethod
    def _print_notfound(source, films, new=()):
        missing = [f for f in films if not f.found and _reportable(f)]
        print(f"[{source.key}] {len(missing)} notfound{':' if missing else ''}")
        for film in missing:
            mark = " (NEW)" if any(film is f for f in new) else ""
            print(f"  {source.describe(film)}{mark}")

    def _guard(self, source):
        return _Guard(self.report, source.key)


def _reportable(film):
    """Missing short films are expected, so they are recorded but not printed or alerted."""
    return film.extra.get("type") != "short"


class _Guard:
    """Turns an exception into a reported failure, so the other lists still run."""

    def __init__(self, report, key):
        self.report, self.key = report, key

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if error is None or not isinstance(error, Exception):
            return False
        if not isinstance(error, ListError):
            traceback.print_exception(error)
        message = str(error) if isinstance(error, ListError) else repr(error)
        self.report.failure(f"{self.key}: {one_line(message)}")
        return True


def reconcile(rows, films):
    """Compare saved rows with freshly parsed films. Refreshes the details of known rows in
    place (never their id or position) and returns (films not known yet, rows not in films)."""
    by_article = {r.article: r for r in rows if r.article}
    by_name = {}
    for row in rows:
        by_name.setdefault((normalise(row.name), row.year), []).append(row)
    fresh, seen = [], set()
    for film in films:
        row = by_article.get(film.article)
        if row is None:
            # Two films may share a name and year; if both have articles, those decide.
            row = next((r for r in by_name.get((normalise(film.name), film.year), [])
                        if not (r.article and film.article)), None)
        if row is None or id(row) in seen:
            fresh.append(film)
            continue
        seen.add(id(row))
        _refresh(row, film)
    return fresh, [r for r in rows if id(r) not in seen]


def _refresh(row, film):
    row.name, row.release_date, row.extra = film.name, film.release_date, film.extra
    row.runtime, row.other_names = film.runtime, film.other_names
