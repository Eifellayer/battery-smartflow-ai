"""Prüft neue Commits auf die Arbeitsregeln des Forks.

Geprüft wird nur, was der Aufruf als Commit-Bereich übergibt; ältere Commits
bleiben unverändert. Regeln:
- keine Zeile "Claude-Session:" und kein Link auf eine Sitzung,
- Autor und Committer "Eifellayer" mit der GitHub-Noreply-Adresse.
  Ausnahme: Commits, die GitHub selbst beim Zusammenführen im Browser
  erstellt, tragen GitHub als Committer.

Aufruf: python pruefe_commits.py <git-rev-list-Argumente ...>
"""

from __future__ import annotations

import re
import subprocess
import sys

NAME = "Eifellayer"
EMAIL = "14140113+Eifellayer@users.noreply.github.com"
GITHUB_COMMITTER = ("GitHub", "noreply@github.com")
SESSION_LINE = re.compile(r"^\s*claude-session\s*:", re.IGNORECASE | re.MULTILINE)
SESSION_LINK = re.compile(r"claude\.ai/code/session", re.IGNORECASE)


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def problems_for(commit: str) -> list[str]:
    fields = git(
        "show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce%x00%B", commit
    ).split("\x00", 4)
    author_name, author_email, committer_name, committer_email, message = fields
    found: list[str] = []
    if SESSION_LINE.search(message):
        found.append("Zeile „Claude-Session:“ in der Commit-Nachricht")
    if SESSION_LINK.search(message):
        found.append("Link auf eine Sitzung in der Commit-Nachricht")
    if (author_name, author_email) != (NAME, EMAIL):
        found.append(f"Autor ist „{author_name} <{author_email}>“")
    if (committer_name, committer_email) not in (
        (NAME, EMAIL),
        GITHUB_COMMITTER,
    ):
        found.append(f"Committer ist „{committer_name} <{committer_email}>“")
    return found


def main(rev_list_args: list[str]) -> int:
    commits = [c for c in git("rev-list", *rev_list_args).split() if c]
    print(f"Zu prüfende neue Commits: {len(commits)}")
    failed = False
    for commit in commits:
        found = problems_for(commit)
        if found:
            failed = True
            for problem in found:
                print(f"::error::{commit[:12]}: {problem}")
        else:
            print(f"{commit[:12]}: in Ordnung")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
