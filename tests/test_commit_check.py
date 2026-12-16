"""Tests für die Commit-Prüfung auf GitHub."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "pruefe_commits.py"
GOOD = ("Eifellayer", "14140113+Eifellayer@users.noreply.github.com")


class CommitCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.repo = Path(self.tempdir.name)
        self.git("init", "-q")

    def git(self, *args: str, who=GOOD) -> str:
        env = dict(os.environ)
        env.update({
            "GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1],
            "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1],
        })
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=env, check=True,
            capture_output=True, text=True,
        ).stdout.strip()

    def commit(self, message: str, who=GOOD) -> str:
        self.git("commit", "-q", "--allow-empty", "-m", message, who=who)
        return self.git("rev-parse", "HEAD")

    def check(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=self.repo,
            capture_output=True, text=True,
        )

    def test_clean_commit_passes(self) -> None:
        self.commit("Version: kurze Beschreibung\n\nCo-Authored-By: Hilfe <a@b.c>")
        self.assertEqual(self.check("HEAD").returncode, 0)

    def test_session_line_fails(self) -> None:
        self.commit("Version\n\nClaude-Session: https://claude.ai/code/session_x")
        result = self.check("HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Claude-Session", result.stdout)

    def test_private_author_fails(self) -> None:
        self.commit("Version", who=("Eifellayer", "privat@example.org"))
        result = self.check("HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Autor", result.stdout)

    def test_only_new_commits_are_checked(self) -> None:
        old = self.commit("Alt\n\nClaude-Session: x")
        self.commit("Neu")
        self.assertEqual(self.check(f"{old}..HEAD").returncode, 0)


if __name__ == "__main__":
    unittest.main()
