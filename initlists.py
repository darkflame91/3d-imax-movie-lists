#!/usr/bin/env python3
"""Rebuild the CSVs and TMDB lists from scratch."""
import sys

from movielists.cli import main

if __name__ == "__main__":
    sys.exit(main("init"))
