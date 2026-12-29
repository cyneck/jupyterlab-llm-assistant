"""Sandboxed file browsing and Git helpers for the pi JupyterLab sidebar."""

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List

IGNORE_DIRS = frozenset({
    ".git", ".pi", ".llm-assistant", ".ipynb_checkpoints", "__pycache__", ".pytest_cache", "node_modules"
})
MAX_FILE_BYTES = 256 * 1024
MAX_DIFF_BYTES = 128 * 1024
MAX_ENTRIES_PER_DIR = 300
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")


class WorkspaceError(ValueError):
    """Invalid or out-of-sandbox workspace request."""


def _root(bridge: Any) -> Path:
    return Path(bridge.cwd).resolve()


def safe_path(root: Path, rel: str = "") -> Path:
    """Resolve a relative path and enforce that it stays inside root."""
    if not isinstance(rel, str):
        raise WorkspaceError("Path must be a string")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise WorkspaceError("Only relative paths are allowed")
    root = Path(root).resolve()
    candidate = (root / rel).resolve() if rel else root
    if candidate != root and root not in candidate.parents:
        raise WorkspaceError("Path outside workspace root")
    if any(part.casefold() in {".llm-assistant", ".pi"} for part in candidate.relative_to(root).parts):
        raise WorkspaceError("Assistant configuration is private")
    return candidate


def list_tree(root: Path, rel: str = "", depth: int = 2) -> Dict[str, Any]:
    """List a compact directory tree under root (relative paths only)."""
    root = Path(root).resolve()
    target = safe_path(root, rel)
    if not target.is_dir():
        raise WorkspaceError("Not a directory")

    entries: List[Dict[str, Any]] = []

    def walk(current: Path, prefix: str, level: int) -> None:
        try:
            with os.scandir(current) as iterator:
                items = sorted(
                    iterator,
                    key=lambda item: (not item.is_dir(follow_symlinks=False), item.name.lower())
                )
        except OSError as exc:
            raise WorkspaceError(f"Cannot read directory: {exc}") from exc

        count = 0
        for item in items:
            if item.name in IGNORE_DIRS or item.is_symlink():
                continue
            count += 1
            if count > MAX_ENTRIES_PER_DIR:
                break
            rel_path = f"{prefix}/{item.name}" if prefix else item.name
            is_dir = item.is_dir(follow_symlinks=False)
            stat = item.stat(follow_symlinks=False)
            entries.append({
                "name": item.name,
                "path": rel_path,
                "type": "dir" if is_dir else "file",
                "size": 0 if is_dir else stat.st_size,
                "mtime": int(stat.st_mtime)
            })
            if is_dir and level < max(1, min(depth, 4)):
                walk(Path(item.path), rel_path, level + 1)

    walk(target, rel.strip("/"), 1)
    return {
        "root": str(root),
        "path": rel.strip("/"),
        "entries": entries,
        "truncated": len(entries) >= MAX_ENTRIES_PER_DIR
    }


def read_file(root: Path, rel: str) -> Dict[str, Any]:
    """Read a text file (up to MAX_FILE_BYTES) inside the workspace."""
    target = safe_path(Path(root).resolve(), rel)
    if not target.is_file():
        raise WorkspaceError("Not a file")
    size = target.stat().st_size
    with target.open("rb") as handle:
        raw = handle.read(MAX_FILE_BYTES)
    if b"\x00" in raw:
        return {
            "path": rel.strip("/"),
            "binary": True,
            "size": size,
            "content": "（二进制文件，不显示内容）"
        }
    return {
        "path": rel.strip("/"),
        "binary": False,
        "size": size,
        "truncated": size > MAX_FILE_BYTES,
        "content": raw.decode("utf-8", errors="replace")
    }


def _git(root: Path, *args: str, timeout: int = 20) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(Path(root).resolve()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False
        )
    except FileNotFoundError as exc:
        raise WorkspaceError("git executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceError("git command timed out") from exc


def initialize_repository(root, guard):
    """Create local metadata only, never stage user files or alter an existing repository."""
    root = Path(root).resolve()
    if (not root.is_dir() or not guard.policy["autoInitGit"] or guard.stopped or guard.policy["mode"] == "readonly"
            or root == root.parent or root == Path.home().resolve()):
        return False
    # Respect existing worktrees, nested directories and even broken .git pointers.
    if any(os.path.lexists(folder / ".git") for folder in (root, *root.parents)):
        return False
    if any(os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return False
    if (root / "HEAD").exists() and (root / "objects").is_dir():
        return False
    try:
        guard.check_writable(root, root / ".git", recursive=True)
        if _git(root, "rev-parse", "--git-dir").returncode == 0:
            return False
        result = _git(root, "init", "--quiet", "--template=")
        if result.returncode:
            raise WorkspaceError("无法初始化本地仓库")
        info = root / ".git" / "info"
        info.mkdir(exist_ok=True)
        with (info / "exclude").open("x", encoding="utf8") as stream:
            stream.write(".pi/\n.llm-assistant/\n.env\n.env.*\n.ipynb_checkpoints/\n")
    except (OSError, ValueError):
        guard.log("系统", "Git 初始化", "路径只读、未安装 Git 或目录不可写", [str(root)])
        return False
    guard.log("系统", "Git 初始化", "已创建本地仓库，未暂存或提交文件", [str(root)])
    return True


def _ensure_repo(root: Path) -> None:
    result = _git(root, "rev-parse", "--is-inside-work-tree")
    if result.returncode != 0 or result.stdout.strip() != "true":
        raise WorkspaceError("当前工作目录不是 Git 仓库")


def git_status(root: Path) -> Dict[str, Any]:
    """Return branch and short porcelain status."""
    root = Path(root).resolve()
    result = _git(root, "status", "--porcelain=v1", "-b")
    if result.returncode != 0:
        raise WorkspaceError(result.stderr.strip() or "git status failed")

    lines = result.stdout.splitlines()
    branch = ""
    changes: List[Dict[str, str]] = []
    for line in lines:
        if line.startswith("## "):
            branch = line[3:].split("...")[0]
            continue
        if len(line) < 4:
            continue
        changes.append({"status": line[:2], "path": line[3:]})
    return {"isRepo": True, "root": str(root), "branch": branch, "changes": changes}


def git_diff(root: Path, rel: str = "") -> Dict[str, Any]:
    """Return unstaged and staged unified diffs, optionally for one path."""
    root = Path(root).resolve()
    _ensure_repo(root)
    target = safe_path(root, rel)
    path_arg = target.relative_to(root).as_posix() if rel.strip() else None

    def run_diff(*extra: str) -> str:
        args = ["diff", *extra]
        if path_arg:
            args += ["--", path_arg]
        result = _git(root, *args)
        if result.returncode != 0:
            raise WorkspaceError(result.stderr.strip() or "git diff failed")
        output = result.stdout
        if len(output) > MAX_DIFF_BYTES:
            output = output[:MAX_DIFF_BYTES] + "\n... (diff truncated)\n"
        return output

    return {
        "path": path_arg or "",
        "unstaged": run_diff(),
        "staged": run_diff("--cached")
    }


def parse_worktrees(root: Path) -> List[Dict[str, Any]]:
    result = _git(root, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        raise WorkspaceError(result.stderr.strip() or "git worktree list failed")
    items: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            if current:
                items.append(current)
                current = {}
            continue
        if line.startswith("worktree "):
            raw_path = line[len("worktree "):].strip()
            normalized = str(Path(raw_path).resolve()) if raw_path else raw_path
            current = {"path": normalized, "head": "", "branch": "", "detached": False, "bare": False}
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD "):]
        elif line.startswith("branch "):
            current["branch"] = line[len("branch "):].removeprefix("refs/heads/")
        elif line == "detached":
            current["detached"] = True
        elif line == "bare":
            current["bare"] = True
    if current:
        items.append(current)
    return items


def _allowed_worktree_path(root: Path, path: str) -> Path:
    """Worktrees must live under the parent of the notebook working directory."""
    raw = str(path or "").strip()
    if not raw:
        raise WorkspaceError("worktree path is required")
    candidate = Path(raw).expanduser().resolve()
    parent = Path(root).resolve().parent
    if candidate == Path(root).resolve() or (parent != candidate and parent not in candidate.parents):
        raise WorkspaceError("worktree path must be inside the notebook directory's parent")
    return candidate


def validate_branch(branch: str) -> str:
    value = str(branch or "").strip()
    if not BRANCH_RE.match(value) or ".." in value or value.endswith("/") or value.endswith(".lock"):
        raise WorkspaceError("Invalid branch name")
    return value


def worktree_add(root: Path, path: str, branch: str, create_branch: bool = True) -> Dict[str, Any]:
    root = Path(root).resolve()
    _ensure_repo(root)
    target = _allowed_worktree_path(root, path)
    if target.exists():
        raise WorkspaceError("Target path already exists")
    branch_name = validate_branch(branch)
    args = ["worktree", "add"]
    if create_branch:
        args += ["-b", branch_name, str(target)]
    else:
        args += [str(target), branch_name]
    result = _git(root, *args)
    if result.returncode != 0:
        raise WorkspaceError((result.stderr or result.stdout).strip()[:400])
    return {"worktrees": parse_worktrees(root), "activatedPath": str(target)}


def worktree_remove(root: Path, path: str) -> Dict[str, Any]:
    root = Path(root).resolve()
    _ensure_repo(root)
    target = _allowed_worktree_path(root, path)
    if target == Path(root).resolve():
        raise WorkspaceError("Cannot remove the main worktree")
    result = _git(root, "worktree", "remove", str(target))
    if result.returncode != 0:
        raise WorkspaceError((result.stderr or result.stdout).strip()[:400])
    return {"worktrees": parse_worktrees(root)}


def worktree_paths(root: Path) -> List[str]:
    """Return normalized absolute paths of registered git worktrees."""
    return [item["path"] for item in parse_worktrees(root)]
