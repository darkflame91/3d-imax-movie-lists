"""Console output, plus the alert file that the workflow turns into a GitHub issue."""
import os
import re

from .store import write_atomic


class Report:
    def __init__(self):
        self.failures, self.warnings, self.new_notfound = [], [], []

    def failure(self, message):
        print(f"FAILED {message}", flush=True)
        self.failures.append(message)

    def warning(self, message):
        print(f"WARNING {message}", flush=True)
        self.warnings.append(message)

    def markdown(self):
        parts = []
        for heading, lines in (("Failures", self.failures), ("Warnings", self.warnings),
                               ("New films not found on TMDB", self.new_notfound)):
            if lines:
                parts.append(f"### {heading}\n\n" + "\n".join(f"- {code(t)}" for t in lines))
        if self.new_notfound:
            parts.append("To fix one, add its TMDB id to `overrides.csv`; the next update uses it.")
        return "\n\n".join(parts) + "\n" if parts else ""

    def write_alert(self):
        path, text = os.environ.get("ALERT_FILE"), self.markdown()
        if path and text:
            write_atomic(path, text)


def code(text):
    """Untrusted text as a Markdown code span, where @mentions, links and HTML are inert."""
    return "`" + one_line(text).replace("`", "'")[:500] + "`"


def one_line(text):
    return re.sub(r"\s+", " ", str(text)).strip()
