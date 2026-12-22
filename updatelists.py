#!/usr/bin/env python3
"""Add whatever is new in the sources to the CSVs and TMDB lists."""
import sys

from movielists.cli import main

if __name__ == "__main__":
    sys.exit(main("update"))
