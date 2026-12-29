"""Unit tests for pi_rpc.workspace (sandboxed browsing and Git helpers)."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from pi_rpc.workspace import (
    WorkspaceError,
    git_diff,
    git_status,
    list_tree,
    parse_worktrees,
    read_file,
    safe_path,
    worktree_add,
    worktree_remove,
)


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    )


@unittest.skipUnless(shutil.which("git"), "git not available")
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.parent = Path(self.tmp.name).resolve()
        self.root = self.parent / "repo"
        self.root.mkdir()
        _git(self.root, "init", "-b", "main")
        _git(self.root, "config", "user.email", "test@example.com")
        _git(self.root, "config", "user.name", "Test")
        (self.root / "hello.py").write_text("print('v1')\n", encoding="utf-8")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "note.md").write_text("# Title\n", encoding="utf-8")
        (self.root / "binary.bin").write_bytes(b"\x00\x01\x02")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-m", "init")
        (self.root / "hello.py").write_text("print('v2')\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_safe_path_blocks_escape_and_absolute(self):
        self.assertEqual(safe_path(self.root, "sub/note.md"), self.root / "sub" / "note.md")
        with self.assertRaises(WorkspaceError):
            safe_path(self.root, "../outside")
        with self.assertRaises(WorkspaceError):
            safe_path(self.root, "/etc/passwd")

    def test_list_tree_and_read_file(self):
        tree = list_tree(self.root, "", depth=2)
        paths = {item["path"] for item in tree["entries"]}
        self.assertIn("hello.py", paths)
        self.assertIn("sub", paths)
        self.assertIn("sub/note.md", paths)
        self.assertNotIn("binary.bin/.git", paths)

        content = read_file(self.root, "hello.py")
        self.assertFalse(content["binary"])
        self.assertEqual(content["content"].replace("\r\n", "\n"), "print('v2')\n")

        binary = read_file(self.root, "binary.bin")
        self.assertTrue(binary["binary"])

        with self.assertRaises(WorkspaceError):
            read_file(self.root, "../outside")

    def test_git_status_and_diff(self):
        status = git_status(self.root)
        self.assertTrue(status["isRepo"])
        self.assertIn("main", status["branch"])
        self.assertTrue(any(c["path"] == "hello.py" for c in status["changes"]))

        diff = git_diff(self.root, "hello.py")
        self.assertIn("print('v2')", diff["unstaged"])
        self.assertIn("-print('v1')", diff["unstaged"])

    def test_worktree_add_remove(self):
        wt_path = self.parent / "repo-wt"
        result = worktree_add(self.root, str(wt_path), "feature-test", create_branch=True)
        self.assertTrue(any(Path(item["path"]).resolve() == wt_path for item in result["worktrees"]))
        self.assertTrue((wt_path / "hello.py").is_file())

        removed = worktree_remove(self.root, str(wt_path))
        self.assertFalse(
            any(Path(item["path"]).resolve() == wt_path for item in removed["worktrees"])
        )

        with self.assertRaises(WorkspaceError):
            worktree_add(self.root, str(self.parent.parent / "outside-wt"), "bad-branch")


if __name__ == "__main__":
    unittest.main()
