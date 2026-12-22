"""HTTP session with timeouts, retries with backoff, and an optional rate limit."""
import threading
import time

import requests
from requests.adapters import HTTPAdapter

from .model import ListError

USER_AGENT = "3d-imax-movie-lists/1.0"
WORKERS = 16
ATTEMPTS = 5
MAX_WAIT = 300  # give up rather than wait longer than this


class Http:
    def __init__(self, per_second=None):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.session.mount("https://", HTTPAdapter(pool_maxsize=WORKERS))
        self._gap = 1 / per_second if per_second else 0
        self._next = 0.0
        self._lock = threading.Lock()

    def _wait_turn(self):
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self._gap
        time.sleep(start - now)

    def _pause_all(self, seconds):
        with self._lock:
            self._next = max(self._next, time.monotonic() + seconds)

    def request(self, method, url, repeatable=True, **kwargs):
        """Return the final response, whatever its status. Retries 429 always, and network
        errors and 5xx only when repeating the request is safe."""
        for attempt in range(1, ATTEMPTS + 1):
            self._wait_turn()
            delay = 2 ** (attempt - 1)
            try:
                response = self.session.request(method, url, timeout=(10, 60), **kwargs)
            except requests.RequestException as error:
                if attempt == ATTEMPTS or not repeatable:
                    raise ListError(f"cannot reach {url}: {type(error).__name__}") from error
                time.sleep(delay)
                continue
            limited = response.status_code == 429
            if attempt == ATTEMPTS or not (limited or (repeatable and response.status_code >= 500)):
                return response
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                delay = int(retry_after) + 1
                if delay > MAX_WAIT:
                    raise ListError(f"{url} is rate limited for {delay} s; try again later")
            if delay > 10:
                print(f"  waiting {delay} s, as {url.split('/')[2]} asked", flush=True)
            if limited:
                self._pause_all(delay)  # hold back every thread, not just this one
            else:
                time.sleep(delay)

    def get_json(self, url, **params):
        return self._json(self.request("GET", url, params=params), url)

    def post_json(self, url, **data):
        """POST a read-only query that is too long for a URL."""
        return self._json(self.request("POST", url, data=data), url)

    @staticmethod
    def _json(response, url):
        if response.status_code != 200:
            raise ListError(f"{url} returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as error:
            raise ListError(f"{url} did not return JSON") from error
