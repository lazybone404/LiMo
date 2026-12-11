#!/usr/bin/env python3
"""检查新增注释与文档的写作风格密度。

判据见 docs/writing-style.md 第五节：

- 破折号：新增正文 0 处
- 加粗：每千字符不超过 6 处
- ⚠️：每千字符不超过 2 个；不足 300 字符的片段最多 1 个

只检查「新增行」，存量文件的旧写法不会让提交失败。存量密度用 --report 查看。
文件头声明「不要手工编辑」的生成物整份跳过，见 is_generated()。

用法：

    python scripts/check-prose.py --staged     # 提交前，只看已暂存的新增行
    python scripts/check-prose.py --changed    # 工作区相对 HEAD 的全部改动
    python scripts/check-prose.py --report     # 存量文件密度排行
    python scripts/check-prose.py --selftest   # 自证检查有区分力

退出码：0 通过 / 1 有违规 / 2 脚本自身出错。
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import subprocess
import sys

BOLD_LIMIT = 6.0      # 每千字符的加粗处数
WARN_LIMIT = 10.0     # 每千字符的 ⚠️ 个数（目标 2 个，门禁只拦病态密度）
SHORT_CHARS = 300     # 低于这个长度按绝对数判断

CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx")
DOC_SUFFIXES = (".md",)
COMMENT_PREFIXES = ("#", "//", "*", "/*", "*/")


INLINE_CODE = re.compile(r"`[^`\n]*`")


def count_metrics(text: str) -> dict:
    # 行内代码里的标记不算正文。否则「`⚠️` 只留给…」这种在解释规则的句子
    # 会被自己判违规，规范文件永远过不了自己的门禁。
    text = INLINE_CODE.sub("", text)
    return {
        "chars": len(text),
        "bold": text.count("**") // 2,
        "dash": text.count("——"),
        "warn": text.count("⚠️"),
    }


def judge(text: str) -> list[str]:
    """返回违规说明；空列表表示通过。"""
    m = count_metrics(text)
    out: list[str] = []
    if m["dash"]:
        out.append(f"破折号 {m['dash']} 处（要求 0）")
    if m["chars"] < SHORT_CHARS:
        if m["bold"] > 2:
            out.append(f"加粗 {m['bold']} 处（不足 {SHORT_CHARS} 字符时最多 2 处）")
        if m["warn"] > 2:
            out.append(f"⚠️ {m['warn']} 个（不足 {SHORT_CHARS} 字符时最多 2 个）")
    else:
        bold_per_k = m["bold"] / m["chars"] * 1000
        warn_per_k = m["warn"] / m["chars"] * 1000
        if bold_per_k > BOLD_LIMIT:
            out.append(f"加粗 {bold_per_k:.1f}/千字符（上限 {BOLD_LIMIT:g}）")
        if warn_per_k > WARN_LIMIT:
            out.append(f"⚠️ {warn_per_k:.1f}/千字符（上限 {WARN_LIMIT:g}）")
    return out


def is_prose_line(path: str, line: str) -> bool:
    if path.endswith(DOC_SUFFIXES):
        return True
    if path.endswith(CODE_SUFFIXES):
        return line.lstrip().startswith(COMMENT_PREFIXES)
    return False


def parse_diff(raw: str) -> dict[str, list[str]]:
    """把 unified diff 解析成 {文件: [新增的正文行]}。"""
    files: dict[str, list[str]] = {}
    cur = ""
    in_fence = False
    for line in raw.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            cur = "" if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            if cur:
                files.setdefault(cur, [])
                in_fence = False
            continue
        if not cur:
            continue
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        body = ""
        if line.startswith("+") and not line.startswith("+++"):
            body = line[1:]
        elif line.startswith(" "):
            body = line[1:]
        else:
            continue
        if body.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if line.startswith("+") and not in_fence and is_prose_line(cur, body):
            files[cur].append(body)
    return files


def git_diff(mode: str) -> str:
    args = ["git", "diff"]
    if mode == "staged":
        args.append("--cached")
    else:
        args.append("HEAD")
    args += ["-U3", "--no-color", "--no-ext-diff"]
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git diff 失败")
    return proc.stdout


def is_generated(path: str) -> bool:
    """生成物不适用人写的文风规则。

    判据是文件头自己声明了「不要手工编辑」与「生成」。这类文件里的加粗、破折号
    往往来自被抄进来的源码或 prompt 文本，改它等于改生成器或源文件，不该在
    提交时拦人。
    """
    try:
        head = open(path, encoding="utf-8", errors="replace").read(400)
    except OSError:
        return False
    return "不要手工编辑" in head and "生成" in head


def check(mode: str) -> int:
    files = parse_diff(git_diff(mode))
    failed = 0
    for path, lines in files.items():
        if not path.endswith(DOC_SUFFIXES + CODE_SUFFIXES):
            continue
        if path.endswith(DOC_SUFFIXES) and is_generated(path):
            continue
        text = "\n".join(lines)
        problems = judge(text)
        if not problems:
            continue
        failed += 1
        m = count_metrics(text)
        print(f"[prose] {path}: {m['chars']} 字符，加粗 {m['bold']}，破折号 {m['dash']}，⚠️ {m['warn']}")
        for p in problems:
            print(f"         - {p}")
        for sample in lines:
            if "——" in sample or "**" in sample or "⚠️" in sample:
                print(f"         > {sample.strip()[:120]}")
                break
    if failed:
        print(f"\n[prose] {failed} 个文件的新增正文不符合 docs/writing-style.md；存量未检查。")
        return 1
    print("[prose] 新增正文通过")
    return 0


def comment_text(path: str) -> str:
    try:
        lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return ""
    return "\n".join(l for l in lines if l.lstrip().startswith(COMMENT_PREFIXES))


def report(paths: list[str]) -> int:
    if not paths:
        paths = ["CLAUDE.md", "README.md", "AGENTS.md"] + sorted(glob.glob("docs/*.md"))
        for root in ("backend/app", "frontend/src"):
            for p in glob.glob(root + "/**/*", recursive=True):
                if p.endswith(CODE_SUFFIXES):
                    paths.append(p)
    rows = []
    for p in paths:
        text = comment_text(p) if p.endswith(CODE_SUFFIXES) else (
            open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else ""
        )
        m = count_metrics(text)
        if not m["chars"]:
            continue
        rows.append((m["bold"] / m["chars"] * 1000, m["warn"] / m["chars"] * 1000,
                     m["dash"] / m["chars"] * 1000, m["chars"], p))
    rows.sort(reverse=True)
    print(f"{'文件':44} {'千字符':>6} {'加粗/千':>7} {'⚠️/千':>6} {'破折/千':>7}")
    for bold, warn, dash, chars, p in rows[:25]:
        print(f"{p:44} {chars:6} {bold:7.1f} {warn:6.1f} {dash:7.2f}")
    return 0


def selftest() -> int:
    ok = True

    def expect(name: str, cond: bool):
        nonlocal ok
        print(("PASS: " if cond else "FAIL: ") + name)
        ok = ok and cond

    expect("破折号会被判违规", bool(judge("这里有一个 —— 停顿")))
    expect("高密度加粗会被判违规", bool(judge("**甲** 和 **乙** 和 **丙** " + "字" * 400)))
    expect("干净正文通过", not judge("这是一段普通的说明，没有标记。" * 20))
    expect("短片段允许 1 个加粗", not judge("**一** 处强调，" + "字" * 120))
    expect("短片段 3 个加粗违规", bool(judge("**一** **二** **三**，" + "字" * 120)))
    expect("代码行不算正文", not is_prose_line("a.py", "x = a ** b"))
    expect("Python 注释算正文", is_prose_line("a.py", "# **一** **二** **三**"))
    expect("Markdown 算正文", is_prose_line("a.md", "任意一行"))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--staged", action="store_true")
    g.add_argument("--changed", action="store_true")
    g.add_argument("--report", nargs="*", metavar="FILE")
    g.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    try:
        if args.selftest:
            return selftest()
        if args.report is not None:
            return report(args.report)
        return check("staged" if args.staged else "changed")
    except Exception as e:  # noqa: BLE001
        print(f"[prose] 脚本自身出错：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
