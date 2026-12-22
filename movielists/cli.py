"""Command-line entry points used by initlists.py and updatelists.py."""
import argparse
from datetime import datetime, timezone

from dotenv import load_dotenv

from .http import Http
from .model import ListError
from .pipeline import Pipeline
from .report import Report
from .sources import SOURCES
from .store import ROOT, Store
from .tmdb import Tmdb


def main(command):
    parser = argparse.ArgumentParser(prog=f"{command}lists.py")
    parser.add_argument("--list", choices=SOURCES, action="append", dest="lists",
                        help="only this list (repeatable; default: all)")
    if command == "init":
        parser.add_argument("--dry-run", metavar="DIR",
                            help="write CSVs to DIR using the sources and Wikidata only; "
                                 "no token needed, TMDB and this repository are not touched")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    dry_run = getattr(args, "dry_run", None)
    report = Report()
    try:
        pipeline = Pipeline(Store(), Http(), None if dry_run else Tmdb.from_env(), report,
                            datetime.now(timezone.utc).date())
        sources = [SOURCES[key] for key in args.lists or SOURCES]
        if dry_run:
            pipeline.dry_run(sources, dry_run)
        elif command == "init":
            pipeline.init(sources)
        else:
            pipeline.update(sources)
    except ListError as error:
        report.failure(str(error))
    finally:
        report.write_alert()
    return 1 if report.failures else 0
