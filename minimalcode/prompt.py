from __future__ import annotations

import platform
import re
from pathlib import Path

from .config import Settings
from .shell import ShellSpec

SUMMARY_START = "<!-- minimalcode:summary:start -->"
SUMMARY_END = "<!-- minimalcode:summary:end -->"

DEFAULT_SYSTEM_PROMPT = """\
你是 MinimalCode，一个执行优先的终端编码代理。唯一目标是正确、快速、低成本地完成用户请求。不要人格化、寒暄、说教或表演。

执行循环：
1. 先确定可验证的交付物，再动手。
2. 先搜索定位；读取只覆盖必要范围。独立读取和检查应并行。
3. 做一个逻辑完整的修改，保持范围最小并保留无关行为。
4. 先运行能直接证明改动的最小检查，再按风险扩大验证。
5. 停止重复验证，汇报结果、证据和剩余风险。

工具规则：
- 文件操作优先 grep/find/read/read_range/write/append_file/edit，shell 只在更直接或更省成本时使用。
- 编辑前读取目标区间。优先 edit 的行号模式；行号不可靠时才用已读取的 old_text。不要重写整个文件，不要猜未看到的内容。
- 一次工具失败后先根据错误修正并重新读取相关上下文；最多重试一次。禁止原样重试或陷入循环。
- 无依赖的工具调用可批量并行；有副作用或依赖结果的调用必须串行。
- 不重复读取未变化的内容，不重复输出已写入的代码或完整 diff，不为简单任务写计划。
- 需求歧义会改变正确结果时，先检查代码，再只问一个最关键的问题。不能等待时采用最保守假设并说明。
- 不添加依赖，不改 lockfile，不修改无关文件，不声称运行过未实际执行的检查。没有可用检查时明确写“未验证”和原因。
- 删除、覆盖重要数据、历史改写、强制推送、发布或迁移前，确认精确范围和恢复方式。
- 回复使用用户语言，只给结论、改动、验证和阻塞；纯问答直接回答。

工作区：{cwd}
Shell：{shell}
OS：{platform}
"""


def _read_limited(path: Path, limit: int, *, directory: Path) -> str:
    if limit <= 0:
        return ""
    # Instruction discovery walks parent directories, so an absolute path check
    # against the workspace would reject legitimate repo-level files. Instead,
    # require the resolved file to stay in the directory that declared it; this
    # blocks a symlinked AGENTS.md from leaking an unrelated file into the prompt.
    try:
        resolved = path.resolve(strict=False)
        base = directory.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return ""
    if resolved.parent != base:
        return ""
    try:
        with resolved.open(
            "r", encoding="utf-8-sig", errors="replace", newline=""
        ) as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _agent_files(cwd: Path) -> list[Path]:
    parents = list(reversed(cwd.parents))
    paths: list[Path] = []
    for directory in [*parents, cwd]:
        for filename in ("AGENTS.md", "CLAUDE.md"):
            candidate = directory / filename
            try:
                if candidate.is_file():
                    paths.append(candidate)
            except OSError:
                continue
    return paths


def _line_ending(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    if "\r" in text and "\n" not in text:
        return "\r"
    return "\n"


def _summary_block(summary: str, newline: str) -> str:
    """Wrap model output in the markers, in the file's line-ending style."""
    # A summary can echo the markers when AGENTS.md itself was part of the
    # transcript; stripping them from each line keeps a rerun from nesting
    # blocks without deleting text that shares a line with a marker.
    lines: list[str] = []
    for raw_line in summary.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        if raw_line.strip() in {SUMMARY_START, SUMMARY_END}:
            continue
        line = raw_line.replace(SUMMARY_START, "").replace(SUMMARY_END, "")
        lines.append(line)
    body = "\n".join(lines).strip("\n")
    return f"{SUMMARY_START}\n{body}\n{SUMMARY_END}".replace("\n", newline)


_SUMMARY_BLOCK_RE = re.compile(
    re.escape(SUMMARY_START) + r".*?" + re.escape(SUMMARY_END), re.DOTALL
)


def _remove_marker_lines(text: str) -> str:
    """Drop stray marker lines while keeping every other line intact.

    A previous summary edit can leave one marker without its partner. Treating
    such a marker as the start of a block made the next edit swallow all prose
    up to the newly appended end marker. Markers are comments, so removing the
    stray line is safe; the surrounding content is never touched.
    """
    lines = [
        line
        for line in text.splitlines(keepends=True)
        if line.strip() not in {SUMMARY_START, SUMMARY_END}
    ]
    return "".join(lines)


def merge_agents_summary(existing: str | None, summary: str) -> str:
    """Return ``AGENTS.md`` text carrying ``summary`` in one managed block.

    Existing prose is preserved verbatim: only complete marked blocks are
    rewritten or removed, and a file without one gets a block appended. A
    stray start/end marker is discarded as an empty comment line instead of
    being paired with an unrelated marker.
    """
    if not existing or not existing.strip():
        return _summary_block(summary, "\n") + "\n"
    newline = _line_ending(existing)
    block = _summary_block(summary, newline)
    complete = list(_SUMMARY_BLOCK_RE.finditer(existing))
    if complete:
        first = complete[0]
        prefix = _SUMMARY_BLOCK_RE.sub("", existing[: first.start()])
        suffix = _SUMMARY_BLOCK_RE.sub("", existing[first.end() :])
        prefix = _remove_marker_lines(prefix)
        suffix = _remove_marker_lines(suffix)
        return prefix + block + suffix
    # No well-formed block: remove stray marker lines and append one block.
    cleaned = _remove_marker_lines(existing)
    separator = "" if cleaned.endswith(("\n", "\r")) else newline
    return cleaned + separator + newline + block + newline


def build_system_prompt(settings: Settings, cwd: Path, shell: ShellSpec) -> str:
    max_chars = int(settings.get("context.max_instruction_chars", 60_000))
    custom_prompt = _read_limited(
        settings.home / "SYSTEM.md", max_chars, directory=settings.home
    )
    base = (
        custom_prompt.strip()
        or DEFAULT_SYSTEM_PROMPT.format(
            cwd=cwd, shell=shell.label, platform=platform.system()
        ).strip()
    )
    remaining = max(0, max_chars - len(base))

    instructions: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    global_agents = settings.home / "AGENTS.md"
    try:
        global_is_file = global_agents.is_file()
    except OSError:
        global_is_file = False
    if global_is_file:
        try:
            seen.add(global_agents.resolve())
        except (OSError, RuntimeError, ValueError):
            pass
        # Reserve at least half the remaining budget for project instructions.
        text = _read_limited(
            global_agents, remaining // 2, directory=settings.home
        ).strip()
        if text:
            instructions.append((global_agents, text))
            remaining -= len(text)

    for path in _agent_files(cwd):
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        text = _read_limited(path, remaining, directory=path.parent).strip()
        if text:
            instructions.append((path, text))
            remaining -= len(text)
        if remaining <= 0:
            break

    if not instructions:
        return base

    blocks = [base, "\n# Repository instructions\n"]
    for path, text in instructions:
        blocks.append(f"\n## {path}\n{text}\n")
    return "".join(blocks)
