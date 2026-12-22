#!/usr/bin/env python3
"""One-time setup: obtain a TMDB user access token and store it in .env."""
import os
import sys

import requests
from dotenv import load_dotenv, set_key

from movielists.store import ROOT

API = "https://api.themoviedb.org/4/auth"


def post(path, token, **body):
    response = requests.post(f"{API}/{path}", json=body, timeout=30,
                             headers={"Authorization": f"Bearer {token}"})
    data = response.json()
    if not data.get("success"):
        sys.exit(f"TMDB refused {path}: {data.get('status_message', response.status_code)}")
    return data


def main():
    env = ROOT / ".env"
    load_dotenv(env)
    read_token = os.environ.get("TMDB_READ_TOKEN", "").strip()
    if not read_token:
        sys.exit("Set TMDB_READ_TOKEN in .env first (see .env.example).")
    request_token = post("request_token", read_token)["request_token"]
    print("Open this page while signed in to TMDB and approve access:\n")
    print(f"  https://www.themoviedb.org/auth/access?request_token={request_token}\n")
    input("Press Enter once approved... ")
    access = post("access_token", read_token, request_token=request_token)
    env.touch(mode=0o600)
    set_key(env, "TMDB_ACCESS_TOKEN", access["access_token"])
    env.chmod(0o600)
    print("Saved TMDB_ACCESS_TOKEN to .env.")


if __name__ == "__main__":
    main()
