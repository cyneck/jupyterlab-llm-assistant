"""Expert roster validation, scheduling and isolated patch delivery."""
import asyncio
import re
from pathlib import Path

MODES = ("parallel", "pipeline", "lead", "worktree")

PATCH_RULES = """你是独立工作树的实现专家。只读检查代码后，给出一份可由 git apply 执行的文本补丁。
必须使用单个 fenced diff 代码块，包含 --- a/路径、+++ b/路径 和带行号的 @@ 区块。
仅处理你的分工。不要运行命令、修改文件或提交。系统会校验并应用补丁。块外说明改动、风险和测试建议。"""


def roster(data):
    mode = data.get("mode", "parallel")
    if mode not in MODES:
        raise ValueError("未知协作模式")
    members = data.get("experts")
    if members is None:
        members = [{"role": "研究员", "task": s} for s in data.get("parts", "").splitlines() if s.strip()]
    if not isinstance(members, list) or not (2 if mode == "lead" else 1) <= len(members) <= 12:
        raise ValueError("每组最多 12 人，负责人模式至少 2 人")
    jobs = []
    for member in members:
        if not isinstance(member, dict):
            raise ValueError("专家配置无效")
        role, task = (member.get(k, "") for k in ("role", "task"))
        if not all(isinstance(s, str) and s.strip() for s in (role, task)) or len(role) > 64:
            raise ValueError("请填写每名专家的角色和职责")
        job = dict(role=role.strip(), task=task.strip(), status="waiting", report="")
        if member.get("model"):
            job.update(model=member["model"], provider=member.get("provider"))
        jobs.append(job)
    return mode, jobs


def stages(mode, jobs):
    if mode == "pipeline":
        return [[j] for j in jobs]
    if mode == "lead":
        return [jobs[:1], jobs[1:]]
    return [jobs]


def brief(jobs, budget=12000):
    return "\n".join(f"{j.get('role', '专家')} · {j['task']}\n{j['report'][:budget // len(jobs)]}"
                     for j in jobs)


async def git(cwd, *args, patch=None):
    proc = await asyncio.create_subprocess_exec(
        "git", "-c", "core.hooksPath=/dev/null", *args, cwd=cwd,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(patch), 90)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise ValueError(err.decode(errors="replace")[:400] or "Git 操作失败")
    return out.decode(errors="replace").strip()


async def prepare(cwd, team, job, index):
    branch = f"pi-team/{team['id'][:12]}-{index + 1}"
    path = Path(cwd).resolve().parent / branch.replace("/", "-")
    if job.get("worktree"):
        if not path.is_dir() or path.is_symlink() or await git(path, "branch", "--show-current") != branch:
            raise ValueError("原工作树不可用，请检查分支")
        if await git(path, "status", "--porcelain"):
            raise ValueError("工作树已有改动，请先人工检查")
    else:
        await git(cwd, "worktree", "add", "-b", branch, str(path), team["base"])
        job.update(worktree=str(path), branch=branch)
    return str(path)


async def apply_report(path, report):
    blocks = re.findall(r"^```(?:diff|patch)[ \t]*\n(.*?)^```[ \t]*$", report, re.M | re.S)
    if len(blocks) != 1:
        raise ValueError("未生成单一 diff 补丁，请检查报告后重试")
    patch = blocks[0].encode()
    await git(path, "apply", "--recount", "--check", "-", patch=patch)
    await git(path, "apply", "--recount", "-", patch=patch)
    return await git(path, "status", "--porcelain")
