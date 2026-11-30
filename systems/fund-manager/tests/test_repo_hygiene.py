"""Repo hygiene tests — runtime artifacts must not dirty the source repo.

Pins the runtime-artifact hygiene contract for output/fm_decision_journal.jsonl:
  - It is a live runtime artifact: present on disk (cron writes to it).
  - It must NOT be git-tracked and must be git-ignored, so live cron
    appends never dirty `git status` in the source repo.

These tests never read, print, or commit journal contents — only the
file's presence and its git/ignore status.
"""
import os
import subprocess
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOURNAL_PATH = "output/fm_decision_journal.jsonl"


def _git(*args):
    return subprocess.run(
        ["git", "-C", REPO_ROOT, *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestJournalRuntimeArtifactHygiene(unittest.TestCase):
    """output/fm_decision_journal.jsonl: on disk, untracked, ignored."""

    def test_journal_jsonl_present_on_disk(self):
        """The live runtime artifact remains on disk (preserved, not deleted)."""
        self.assertTrue(
            os.path.isfile(os.path.join(REPO_ROOT, JOURNAL_PATH)),
            "live runtime artifact must remain on disk",
        )

    def test_gitignore_contains_exact_runtime_path(self):
        """.gitignore lists the exact runtime path on its own line."""
        with open(os.path.join(REPO_ROOT, ".gitignore"), "r") as f:
            lines = [ln.strip() for ln in f]
        self.assertIn(JOURNAL_PATH, lines)

    def test_journal_jsonl_is_git_ignored(self):
        """git check-ignore reports the runtime path as ignored."""
        result = _git("check-ignore", "-q", JOURNAL_PATH)
        self.assertEqual(
            result.returncode, 0,
            "runtime artifact is not ignored — live cron writes will dirty git status",
        )

    def test_journal_jsonl_is_not_git_tracked(self):
        """git ls-files --error-unmatch fails for the runtime path (untracked)."""
        result = _git("ls-files", "--error-unmatch", JOURNAL_PATH)
        self.assertNotEqual(
            result.returncode, 0,
            "runtime artifact is still git-tracked — remove from index only "
            "(git rm --cached), keep the file on disk",
        )


if __name__ == "__main__":
    unittest.main()
