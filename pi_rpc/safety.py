"""One server-side policy for Pi tools, isolated patches and checkpoint restore."""

import asyncio
import ast
import difflib
import hashlib
import json
import os
import re
import stat
import tempfile
import time
import unicodedata
import uuid
import weakref
from collections import deque
from pathlib import Path

from . import reviewer
from .config import resolve_agent_dir
from .preferences import atomic_write

MAX_BYTES = 5 * 1024 * 1024
BLOCKED = {
    ".git",
    ".pi",
    "jupyter-safety",
    "jupyter-work",
    ".kube",
    ".docker",
    "id_rsa",
    "id_ed25519",
    ".ssh",
    ".aws",
    ".gnupg",
    ".jupyter",
    ".llm-assistant",
    "data",
    "datasets",
    "models",
    "checkpoints",
    "backups",
    "node_modules",
    ".venv",
    "venv",
    ".npmrc",
    ".netrc",
    "credentials.json",
    ".gitmodules",
    "auth.json",
}
SUFFIXES = (
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".parquet",
    ".safetensors",
    ".pt",
    ".ckpt",
    ".h5",
    ".pkl",
    ".npy",
    ".npz",
    ".csv",
)
DEFAULT = dict(
    mode="safe",
    protected=[],
    readOnlyPaths=[],
    autoInitGit=True,
    reviewer=reviewer.DEFAULT_REVIEWER,
    maxFiles=20,
    maxOps=500,
    failures=3,
    minutes=60,
)
LIMITS = dict(maxFiles=20, maxOps=500, failures=10, minutes=60)
SECRET = re.compile(r"(?i)(?:api[_-]?key|password|passwd|secret|bearer|token|authorization|sk-[\w-]{10})")


class Denied(ValueError):
    pass


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def canonical(name):
    return unicodedata.normalize("NFC", str(name)).casefold()


def validate_path(name, allow_root=False):
    if not isinstance(name, str) or any(ord(c) < 32 for c in name) or "\\" in name:
        raise Denied("路径格式不合法")
    if name in ("", ".") and allow_root:
        return "."
    if ":" in name or any(p in ("", ".", "..") for p in name.split("/")) or Path(name).is_absolute():
        raise Denied("仅允许工作区相对路径")
    return name


def read_only_rule(value):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise Denied("只读路径无效")
    path = Path(value.strip())
    if ".." in path.parts or (path.anchor and not path.is_absolute()):
        raise Denied("请使用绝对路径或工作区内的相对路径")
    if path.is_absolute():
        return str(path.resolve())
    return validate_path(path.as_posix(), allow_root=True)


def preview(name, old, new):
    def lines(data):
        return [
            "[已隐藏敏感行]" if SECRET.search(s) else s[:300]
            for s in (data or b"").decode("utf8", "replace").splitlines()[:350]
        ]

    return "\n".join(difflib.unified_diff(lines(old), lines(new), name, name, n=2, lineterm=""))[:3500]


def risk(name, data):
    if data is None:
        return "移入回收站"
    if name.lower().endswith(".ipynb"):
        return "Notebook 变更"
    if name.lower().endswith((".sh", ".bat", ".ps1", ".command")):
        return "可执行脚本"
    if re.search(
        rb"(?i)\b(?:rm\s+-|unlink(?:sync)?\s*\(|rm(?:dir)?sync\s*\(|(?:fs|shutil)\s*\.\s*(?:rm|rmtree|rmdir)\s*\(|drop\s+(?:table|database)|delete\s+from|git\s+(?:clean|reset\s+--hard)|truncate\s+table)",
        data,
    ):
        return "可能删除文件或数据的代码"
    if name.lower().endswith(".py"):
        try:
            tree = ast.parse(data)
        except (SyntaxError, ValueError, RecursionError):
            return "无法静态检查 Python"
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if func in {
                    "rmtree",
                    "remove",
                    "unlink",
                    "rmdir",
                    "system",
                    "run",
                    "Popen",
                    "exec",
                    "eval",
                    "truncate",
                    "rename",
                    "replace",
                    "write_text",
                    "open",
                }:
                    return "Python 文件或进程操作"
    return ""


class Safety:
    def __init__(self, bridge):
        self.bridge = bridge
        self.store = resolve_agent_dir(bridge) / "jupyter-safety"
        if self.store.is_symlink():
            raise Denied("安全目录不可为链接")
        self.store.mkdir(mode=0o700, exist_ok=True)
        self.settings = self.store / "policy.json"
        self.policy = dict(DEFAULT)
        if self.settings.exists():
            self.policy.update(json.loads(self.settings.read_text()))
        self.audit_file = self.store / "audit.jsonl"
        self.events = deque(maxlen=150)
        if self.audit_file.exists():
            with self.audit_file.open() as stream:
                for line in deque(stream, maxlen=150):
                    self.events.append(json.loads(line))
        self.pending = {}
        self.locks = {}
        self.counts = {}
        self.task_models = {}
        self.stopped = (self.store / "STOP").exists()
        self.epoch = 0
        self.main = uuid.uuid4().hex
        self.workers = weakref.WeakSet()
        self.timer = None
        self.stopping = False
        self.legacy = {}

    def notify(self):
        self.bridge._broadcast({"type": "safety_changed"})

    def log(self, actor, action, outcome, paths=(), task=""):
        row = dict(
            time=int(time.time()), actor=actor, action=action, outcome=outcome, paths=list(paths), task=task
        )
        with self.audit_file.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.events.append(row)
        self.notify()

    def configure(self, data):
        policy = dict(self.policy, **data)
        if set(policy) != set(DEFAULT) or policy["mode"] not in ("safe", "readonly", "review"):
            raise Denied("未知策略")
        for k, limit in LIMITS.items():
            if type(policy[k]) is not int or not 1 <= policy[k] <= limit:
                raise Denied(f"{k} 范围为 1–{limit}")
        if not isinstance(policy["protected"], list):
            raise Denied("保护目录格式错误")
        for item in policy["protected"]:
            validate_path(item)
        if not isinstance(policy["readOnlyPaths"], list) or type(policy["autoInitGit"]) is not bool:
            raise Denied("只读路径或仓库配置无效")
        policy["readOnlyPaths"] = list(dict.fromkeys(read_only_rule(p) for p in policy["readOnlyPaths"]))
        reviewer.validate(policy["reviewer"])
        atomic_write(self.settings, json.dumps(policy))
        self.invalidate()
        self.policy = policy
        self.log("用户", "保存策略", "完成")

    def invalidate(self):
        self.epoch += 1
        for _, future in list(self.pending.values()):
            if not future.done():
                future.set_result(False)

    def check(self, epoch=None):
        if self.stopped or (epoch is not None and self.epoch != epoch):
            raise Denied("已停止或策略已变化")

    def main_started(self):
        self.main_finished()
        self.main = uuid.uuid4().hex
        self.timer = asyncio.get_running_loop().call_later(
            self.policy["minutes"] * 60, self.trip, self.main
        )

    def main_finished(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.counts.pop(self.main, None)
        self.task_models.pop(self.main, None)

    def trip(self, task):
        info = self.counts.setdefault(task, {})
        if info.get("tripped"):
            return
        info["tripped"] = True
        for work in list(self.workers):
            if task == self.main:
                work.paused = True
                work.save()
            elif task in work.tasks:
                work.tasks[task].cancel()
        if task in self.legacy:
            self.legacy[task].cancel()
        if task == self.main:
            asyncio.create_task(self.bridge.shutdown())
        self.log("系统", "任务熔断", "已中止，检查后再继续", task=task)
        self.bridge._broadcast({"type": "safety_tripped", "task": task})

    def budget(self, task):
        self.check()
        info = self.counts.setdefault(task, dict(ops=0, failures=0, started=time.monotonic()))
        if (
            info.get("tripped")
            or info["ops"] >= self.policy["maxOps"]
            or info["failures"] >= self.policy["failures"]
            or time.monotonic() - info["started"] >= self.policy["minutes"] * 60
        ):
            self.trip(task)
            raise Denied("当前任务已熔断，请停止并检查后重新启动")
        info["ops"] += 1
        return info

    def path(self, root, rel, directory=False):
        rel = validate_path(rel, directory)
        root = Path(root).resolve(strict=True)
        p = root
        for part in Path(rel).parts:
            lower = part.casefold()
            if lower in BLOCKED or lower.startswith(".env") or lower.endswith(SUFFIXES):
                raise Denied("禁止访问受保护路径")
            p = p / part
            if p.is_symlink():
                raise Denied("不允许符号链接")
        if any(
            (canonical(rel) + "/").startswith(canonical(item) + "/") for item in self.policy["protected"]
        ):
            raise Denied("命中自定义保护目录")
        if (
            self.store.parent != root
            and root in self.store.parent.parents
            and (p == self.store.parent or self.store.parent in p.parents)
        ):
            raise Denied("禁止访问代理配置")
        if p == self.store or self.store in p.parents:
            raise Denied("禁止访问安全记录")
        if p.exists():
            st = p.stat()
            if directory:
                if not stat.S_ISDIR(st.st_mode):
                    raise Denied("目标不是目录")
            elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise Denied("只允许无硬链接的普通文件")
            elif st.st_size > MAX_BYTES:
                raise Denied("文件超过 5 MB")
        return p

    def check_writable(self, root, path, recursive=False):
        # Compare complete components, including missing descendants and case variants.
        root = Path(root).resolve()
        target = Path(canonical(Path(path).resolve()))
        for rule in self.policy["readOnlyPaths"]:
            boundary = Path(canonical(root / rule))
            if (
                target == boundary
                or boundary in target.parents
                or (recursive and target in boundary.parents)
            ):
                raise Denied("只读路径禁止修改、删除或恢复")

    def check_worktree(self, root, path, removing=False):
        self.check()
        if self.policy["mode"] == "readonly":
            raise Denied("只读策略禁止变更工作树")
        target = Path(path).expanduser().resolve()
        self.check_writable(root, Path(root) / ".git", recursive=True)
        self.check_writable(root, target, recursive=True)
        if removing:
            for rule in self.policy["readOnlyPaths"]:
                if not Path(rule).is_absolute() and (target / rule).exists():
                    raise Denied("工作树包含只读目录，禁止删除")

    def read(self, root, rel):
        p = self.path(root, rel)
        if not p.exists():
            return None
        data = p.read_bytes()
        if b"\x00" in data or len(data) > MAX_BYTES:
            raise Denied("不支持二进制或超大文件")
        try:
            data.decode("utf8")
        except UnicodeDecodeError:
            raise Denied("只支持 UTF-8 文本文件") from None
        return data

    def view(self):
        history = []
        for path in sorted(self.store.glob("*/meta.json"), reverse=True):
            meta = json.loads(path.read_text())
            if meta.get("status") == "done":
                history.append(
                    {k: meta[k] for k in ("id", "time", "task", "actor", "action", "root", "paths")}
                )
            if len(history) == 100:
                break
        return dict(
            policy=self.policy,
            stopped=self.stopped,
            events=list(reversed(self.events)),
            pending=[card for card, _ in self.pending.values()],
            history=history,
            locks=[dict(path=str(p), actor=a) for p, a in self.locks.items()],
            protected=sorted(BLOCKED) + [".env*"] + ["*" + s for s in SUFFIXES],
        )

    async def _review_settings(self, task):
        settings = self.policy["reviewer"]
        if settings["model"]:
            return settings
        # Keep team reviews bound to the original lead, even after a chat model switch.
        provider, model = self.task_models.get(task, (None, None))
        if task == self.main and not (provider and model):
            state = await self.bridge.send_command({"type": "get_state"}, wait_response=True, timeout=5)
            if state.get("success") and task == self.main:
                current = state["data"].get("model") or {}
                provider, model = current.get("provider"), current.get("id")
        if not provider or not model:
            return None
        resolved = dict(settings, provider=provider, model=model)
        reviewer.validate(resolved)
        return resolved

    async def _audit(self, card, future, request, manual):
        if future.done():
            return
        actor = "审批代理"
        decision, note = "manual", "材料过长或可能包含敏感信息，未发送给模型"
        try:
            if request is not None:
                settings = await self._review_settings(card["task"])
                if future.done():
                    return
                if settings is None:
                    note = "无法确定主任务模型"
                else:
                    actor += " · " + settings["provider"] + "/" + settings["model"]
                    decision, note = await asyncio.wait_for(
                        reviewer.review(self.bridge, settings, request), settings["timeout"]
                    )
        except asyncio.TimeoutError:
            note = "审批代理超时"
        except Exception:
            note = "模型不可用或返回格式无效"
        if future.done() or time.time() >= card["expires"]:
            return
        if SECRET.search(note):
            note = "理由包含疑似敏感信息，已隐藏"
        if decision == "allow" and manual:
            decision, note = "manual", "模型建议允许，策略要求人工确认。" + note
        label = {"allow": "自动允许", "deny": "自动拒绝", "manual": "转人工"}[decision]
        card.update(reviewing=False, reviewNote=note, autoDenied=decision == "deny")
        self.log(
            actor,
            card["action"],
            label + " · " + note,
            card["paths"],
            card["task"],
        )
        if decision != "manual":
            future.set_result(decision == "allow")

    async def approve(
        self, actor, action, task, paths, reason, diff, root, changes=None, old=None, manual=False
    ):
        key = uuid.uuid4().hex
        card = dict(
            id=key,
            root=str(root),
            actor=actor,
            action=action,
            paths=paths,
            reason=reason,
            diff=diff,
            expires=int(time.time()) + 300,
            task=task,
        )
        future = asyncio.get_running_loop().create_future()
        card["reviewing"] = self.policy["reviewer"]["enabled"]
        self.pending[key] = card, future
        audit = None
        try:
            self.log(actor, action, "自动审核中" if card["reviewing"] else "待审批", paths, task)
            if card["reviewing"]:
                # Never pass a shortened preview off as the complete proposed change.
                payload = dict(action=action, paths=paths, reason=reason, actor=actor, workspace=str(root))
                if changes is None:
                    payload["command"] = diff
                elif sum(len(x or b"") for x in [*changes.values(), *old.values()]) <= 12000:
                    payload["files"] = [
                        {
                            "path": n,
                            "before": old[n].decode() if old[n] is not None else None,
                            "after": changes[n].decode() if changes[n] is not None else None,
                        }
                        for n in paths
                    ]
                else:
                    payload = None
                request = json.dumps(payload, ensure_ascii=False) if payload else None
                if request and (len(request) > 16000 or SECRET.search(request)):
                    request = None
                audit = asyncio.create_task(
                    self._audit(card, future, request, manual or self.policy["mode"] == "review")
                )
            if not await asyncio.wait_for(future, 300):
                if card.get("autoDenied"):
                    raise Denied("审批代理拒绝：" + card["reviewNote"])
                raise Denied("审批已拒绝或撤销")
        except asyncio.TimeoutError:
            raise Denied("审批已过期")
        finally:
            self.pending.pop(key, None)
            if audit is not None:
                audit.cancel()
                await asyncio.gather(audit, return_exceptions=True)
            self.notify()

    def decide(self, key, allow):
        card, future = self.pending.get(key, (None, None))
        if not card or future.done() or time.time() >= card["expires"] or type(allow) is not bool:
            raise Denied("审批已失效")
        if allow and card.get("reviewing"):
            raise Denied("安全审核尚未完成")
        self.log("用户", card["action"], "允许一次" if allow else "拒绝", card["paths"], card["task"])
        future.set_result(allow)

    @staticmethod
    def put(path, data, mode):
        if data is None:
            path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                os.chmod(f.name, mode & 0o777)
            # Windows requires closing the temporary file before replacing it.
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)

    async def change(
        self, root, actor, task, action, changes, expected, scope="", restore=False, modes=None
    ):
        # Hold all destination locks across approval; check file contents again just before replacing.
        epoch = self.epoch
        self.check()
        root = Path(root).resolve(strict=True)
        original_root = root.stat()
        names = list(changes)
        if not names or len(names) > self.policy["maxFiles"] or set(expected) != set(names):
            raise Denied("文件数量超出限制或版本不完整")
        if not restore and self.policy["mode"] == "readonly":
            raise Denied("只读模式禁止写入")
        if not restore and sum(v is None for v in changes.values()) > 1:
            raise Denied("禁止批量删除")
        if sum(len(v or b"") for v in changes.values()) > MAX_BYTES:
            raise Denied("单次变更超过 5 MB")
        paths = {name: self.path(root, name) for name in names}
        if len({canonical(p) for p in paths.values()}) != len(paths):
            raise Denied("路径冲突")
        for name, path in paths.items():
            self.check_writable(root, path)
            if scope and not (name == scope or name.startswith(scope + "/")):
                raise Denied("超出专家写入范围")
            if canonical(path) in self.locks:
                raise Denied("文件已被其他操作锁定")
        keys = [canonical(p) for p in paths.values()]
        self.locks.update(dict.fromkeys(keys, actor))
        try:
            old = {}
            size = 0
            for n in names:
                old[n] = self.read(root, n)
                size += len(old[n] or b"")
                if size > MAX_BYTES:
                    raise Denied("备份总量超过 5 MB")
            reasons = set()
            for n, data in changes.items():
                if digest(old[n]) != expected[n]:
                    raise Denied("文件已被其他操作更改，拒绝覆盖")
                if data is not None:
                    if b"\x00" in data:
                        raise Denied("禁止二进制写入")
                    data.decode("utf8")
                reason = risk(n, data)
                if reason:
                    reasons.add(reason)
                if old[n] is not None and (action == "write" or len(data or b"") < len(old[n]) * 0.65):
                    reasons.add("覆盖或大量删减已有文件")
                if max(len(old[n] or b""), len(data or b"")) > 256 * 1024:
                    reasons.add("大文件")
            audit_enabled = self.policy["reviewer"]["enabled"]
            if not restore and (
                audit_enabled or reasons or len(names) > 1 or self.policy["mode"] == "review"
            ):
                diff = "\n".join(preview(n, old[n], changes[n]) for n in names)
                await self.approve(
                    actor,
                    action,
                    task,
                    names,
                    "、".join(sorted(reasons)) or ("批量变更" if len(names) > 1 else "文件变更"),
                    diff[:12000],
                    root,
                    changes,
                    old,
                    manual=len(names) > 1
                    or any(data is None for data in changes.values())
                    or bool(reasons - {"可执行脚本", "Python 文件或进程操作"}),
                )
            self.check(epoch)
            if root.resolve(strict=True) != root or not os.path.samestat(original_root, root.stat()):
                raise Denied("工作区已更换，拒绝覆盖")
            for n in names:
                self.check_writable(root, paths[n])
                if self.read(root, n) != old[n]:
                    raise Denied("审批后文件已改变，拒绝覆盖")
            key = str(time.time_ns()) + "-" + uuid.uuid4().hex
            base = self.store / key
            base.mkdir(mode=0o700)
            meta = dict(
                id=key,
                time=int(time.time()),
                root=str(root),
                rootId=[original_root.st_dev, original_root.st_ino],
                actor=actor,
                task=task,
                paths=names,
                action=action,
                status="prepared",
                entries={},
            )
            for i, n in enumerate(names):
                if old[n] is not None:
                    self.put(base / str(i), old[n], 0o600)
                meta["entries"][n] = dict(
                    before=digest(old[n]),
                    after=digest(changes[n]),
                    mode=paths[n].stat().st_mode & 0o777 if old[n] is not None else 0o600,
                    blob=str(i),
                )
            atomic_write(base / "meta.json", json.dumps(meta))
            written = []
            try:
                for n, data in changes.items():
                    if self.read(root, n) != old[n]:
                        raise Denied("审批后文件已改变，拒绝覆盖")
                    self.put(paths[n], data, (modes or {}).get(n, meta["entries"][n]["mode"]))
                    written.append(n)
                meta["status"] = "done"
                atomic_write(base / "meta.json", json.dumps(meta))
            except Exception:
                for n in reversed(written):
                    if self.read(root, n) == changes[n]:
                        self.put(paths[n], old[n], meta["entries"][n]["mode"])
                raise
            self.log(actor, action, "完成", names, task)
            return "已保存检查点 " + key
        finally:
            for k in keys:
                self.locks.pop(k, None)
            self.notify()

    async def restore(self, key, kind, name=None):
        if not re.fullmatch(r"\d+-[a-f0-9]{32}", key) or kind not in (
            "file",
            "checkpoint",
            "task",
            "agent",
        ):
            raise Denied("无效的恢复请求")
        target = json.loads((self.store / key / "meta.json").read_text())
        root = target["root"]
        current = Path(root).stat()
        if str(Path(root).resolve(strict=True)) != root or target.get("rootId") != [
            current.st_dev,
            current.st_ino,
        ]:
            raise Denied("原工作区路径已改变")
        changes, expected, modes = {}, {}, {}
        for meta_path in sorted(self.store.glob("*/meta.json"), reverse=True):
            m = json.loads(meta_path.read_text())
            if m["root"] != root or m.get("rootId") != target["rootId"] or m["status"] != "done":
                continue
            if kind in ("file", "checkpoint") and m["id"] != key:
                continue
            if m["task"] != target["task"] or (kind == "agent" and m["actor"] != target["actor"]):
                continue
            for n, record in m["entries"].items():
                if kind == "file" and n != name:
                    continue
                if n in changes and digest(changes[n]) != record["after"]:
                    raise Denied("检查点之间有外部修改，拒绝批量回滚")
                expected.setdefault(n, record["after"])
                if len(expected) > self.policy["maxFiles"]:
                    raise Denied("回滚涉及过多文件，请按检查点恢复")
                changes[n] = (
                    None if record["before"] is None else (meta_path.parent / record["blob"]).read_bytes()
                )
                if digest(changes[n]) != record["before"]:
                    raise Denied("备份内容不一致")
                modes[n] = record["mode"]
        return await self.change(
            root, "用户", uuid.uuid4().hex, "恢复", changes, expected, restore=True, modes=modes
        )

    async def tool(self, root, actor, task, tool, args, readonly=False):
        root = Path(root).resolve()
        label = tool if tool in TOOLS else "禁止的工具"
        info = None
        names = []
        try:
            info = self.budget(task)
            epoch = self.epoch
            if tool not in TOOLS or (readonly and tool not in READ_TOOLS):
                raise Denied("该工具未获授权")
            name = args.get("path", ".")
            if isinstance(name, str) and not SECRET.search(name):
                names = [name[:512]]
            if tool in ("list", "search"):
                folder = self.path(root, name, True)
                results = []
                remaining = 300
                if tool == "list":
                    for p in folder.iterdir():
                        try:
                            rel = p.relative_to(root).as_posix()
                            self.path(root, rel, p.is_dir())
                            results.append(rel + ("/" if p.is_dir() else ""))
                        except (Denied, OSError):
                            continue
                        if len(results) >= 500:
                            break
                else:
                    query = args["query"]
                    if not query:
                        raise Denied("搜索词不能为空")
                    for current, dirs, files in os.walk(folder):
                        await asyncio.sleep(0)
                        self.check(epoch)
                        for d in dirs.copy():
                            try:
                                self.path(root, (Path(current) / d).relative_to(root).as_posix(), True)
                            except (Denied, OSError):
                                dirs.remove(d)
                        for f in files:
                            if remaining <= 0 or len(results) >= 100:
                                break
                            remaining -= 1
                            if not remaining % 8:
                                await asyncio.sleep(0)
                                self.check(epoch)
                            rel = (Path(current) / f).relative_to(root).as_posix()
                            try:
                                data = self.read(root, rel)
                                for i, line in enumerate((data or b"").decode().splitlines()):
                                    if query in line:
                                        results.append(f"{rel}:{i + 1}: {line[:300]}")
                                    if len(results) >= 100:
                                        break
                            except (Denied, OSError, UnicodeError):
                                continue
                        if remaining <= 0 or len(results) >= 100:
                            break
                result = "\n".join(results)[:32000] or "无匹配结果"
            elif tool == "command":
                names = []
                cmd = args.get("command")
                if cmd not in ("git status", "git branch", "pwd") or self.policy["mode"] == "readonly":
                    raise Denied("禁止任意 Shell、脚本执行、删除、回退及数据库命令")
                epoch = self.epoch
                await self.approve(actor, tool, task, [], "仅执行固定只读命令", cmd, root)
                self.check(epoch)
                if cmd == "pwd":
                    result = str(root)
                else:
                    from .experts import git

                    flags = (
                        ["status", "--porcelain"] if cmd == "git status" else ["branch", "--show-current"]
                    )
                    result = await git(root, "--no-optional-locks", "-c", "core.fsmonitor=false", *flags)
            else:
                data = self.read(root, name)
                if tool == "read":
                    if data is None:
                        raise Denied("文件不存在")
                    start = max(0, int(args.get("offset", 1)) - 1)
                    result = "\n".join(data.decode().splitlines()[start : start + 500])[:32000]
                else:
                    action = tool
                    if tool == "write":
                        new = args["content"].encode()
                    elif tool == "edit":
                        match = args["old"].encode()
                        if not match or not data or data.count(match) != 1:
                            raise Denied("原文必须唯一匹配")
                        new = data.replace(match, args["new"].encode(), 1)
                        if data == match and len(data) > 256:
                            action = "write"
                    else:
                        if data is None:
                            raise Denied("文件不存在")
                        new = None
                    result = await self.change(root, actor, task, action, {name: new}, {name: digest(data)})
            if tool in READ_TOOLS or tool == "command":
                self.log(actor, label, "完成", names, task)
            info["failures"] = 0
            return result
        except Exception as exc:
            if info:
                info["failures"] += 1
                if info["failures"] >= self.policy["failures"]:
                    self.trip(task)
            self.log(actor, label, str(exc) if isinstance(exc, Denied) else "执行失败", names, task)
            raise

    async def stop(self):
        if self.stopping:
            raise Denied("正在停止")
        self.stopped = True
        self.stopping = True
        try:
            await self._stop_all()
        finally:
            self.stopping = False

    async def _stop_all(self):
        self.invalidate()
        tasks = list(self.legacy.values())
        for task in tasks:
            task.cancel()
        for work in list(self.workers):
            work.paused = True
            work.active = False
            for task in list(work.tasks.values()):
                task.cancel()
                tasks.append(task)
        try:
            atomic_write(self.store / "STOP", "paused")
            for work in list(self.workers):
                work.save()
            self.log("用户", "全部停止", "已锁定")
        finally:
            await self.bridge.shutdown()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.notify()

    def resume(self):
        if self.stopping or not self.stopped:
            raise Denied("停止尚未完成或已解除")
        (self.store / "STOP").unlink(missing_ok=True)
        self.stopped = False
        self.main = uuid.uuid4().hex
        self.counts.clear()
        self.log("用户", "解除停止", "完成")


READ_TOOLS = ("read", "list", "search")
TOOLS = READ_TOOLS + ("edit", "write", "trash", "command")
