#!/usr/bin/env python3
"""从源码生成 docs/prompts-inventory.md。

这个脚本只做一件事：把 `backend/app` 里发给模型的提示词文本原样抄进文档。
抄写是机器做的，所以文档与源码不会各说各话。设计理由、版本变更、为什么撤回
某条规范，这些属于判断，写在源码注释、git 历史与 docs/patterns.md，不在这里。

用法：

    python scripts/gen-prompts-inventory.py            # 写入 docs/prompts-inventory.md
    python scripts/gen-prompts-inventory.py --stdout   # 只打印，不写文件
    python scripts/gen-prompts-inventory.py --check    # 比对，过期时 exit 1
    python scripts/gen-prompts-inventory.py --selftest # 自检抽取逻辑

它不 import 后端模块，纯 AST 解析，因此不依赖运行中的配置与模型。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend" / "app"
OUT_PATH = ROOT / "docs" / "prompts-inventory.md"

# 名字里带这些词的字面量才当成提示词。判据是名字而不是长度：日志文案、错误消息、
# 用户可见提示也常常是很长的字符串，按长度收会把它们一起卷进来。
PROMPT_NAME_RE = re.compile(
    r"(?:^|_)(PROMPTS?|INSTRUCTIONS?|ROLE|TASK|OUTPUT|CONSTRAINTS?|RULES|HINT|"
    r"STYLES?|FORMAT|SUMMARY|QUERY|CLASSIFY|FOLLOWUP|REWRITE|REVISE|COMPRESS|"
    r"SYNTHESIS|OCR|IMAGE|VIDEO|DEEP_WEB|SCOPE|SYSTEM|WEB|BASE|NOTES?|POLISH|"
    r"EXCEL)(?:_|$)"
)

# 名字匹配但内容不是提示词的常量。显式排除，避免下次有人加一个同前缀的普通字符串
# 时被静默收进来。
EXCLUDE_NAMES = {
    "PROMPT_VERSION",
    "PROMPT_FINGERPRINT",
    "FOLLOWUP_FAILED_MSG",
    "MISC_FOLDER_NAME",
}

# 名字里带 PROMPT / OCR 但不是提示词的东西：端点地址、失败提示、基地址。
# 名字判据是粗筛，这一步是精筛。
EXCLUDE_NAME_RE = re.compile(r"(_URL|_PATH|_HOST|_ENDPOINT|_BASE|_FAILED|_ERROR|_MSG|_MESSAGE)(?:_|$)")

# 运行时构建器：最终发给模型的文本由函数拼出来，字面量只是零件。
BUILDER_NAME_RE = re.compile(
    r"^_*(?:build|get)_.*(?:prompt|format|constraint|section|style|language)",
    re.IGNORECASE,
)

MIN_CHARS = 8

# 函数内部的提示词变量，比如 `prompt_text = (...)`。模块级常量用大写，
# 局部变量常常是小写，故这里单独用小写不敏感的正则。
LOCAL_PROMPT_NAME_RE = re.compile(
    r"(?:^|_)(prompt|instruction|system)(?:_|$)", re.IGNORECASE
)


@dataclass
class Entry:
    path: str
    line: int
    name: str
    text: str
    dynamic: bool


@dataclass
class Builder:
    path: str
    line: int
    name: str
    doc: str


@dataclass
class Temperature:
    path: str
    line: int
    call: str
    value: float


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _string_value(
    node: ast.AST,
    names: dict[str, ast.AST] | None = None,
    seen: set[str] | None = None,
) -> tuple[str | None, bool]:
    """把一个表达式还原成文本。

    返回值第二项表示「含运行时拼接」。常量、相邻字符串相加、`Template("...")`、
    `"\\n".join([...])` 都能还原；f-string 与其它调用只保留源码形状并标成动态。
    模块级常量名会被展开，比如 `_STYLE_HEADER + "...".join([...])`。
    """
    if isinstance(node, ast.Name) and names is not None:
        seen = set() if seen is None else seen
        if node.id in seen:
            return None, False
        target = names.get(node.id)
        if target is None:
            return None, False
        return _string_value(target, names, seen | {node.id})

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, False

    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
                continue
            if isinstance(value, ast.FormattedValue):
                text, dyn = _string_value(value.value, names, seen)
                if text is None or dyn:
                    return ast.unparse(node), True
                parts.append(text)
                continue
            return ast.unparse(node), True
        return "".join(parts), False

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, ld = _string_value(node.left, names, seen)
        right, rd = _string_value(node.right, names, seen)
        if left is not None and right is not None:
            return left + right, ld or rd
        # 一边能还原、另一边是运行时表达式（比如 join 一个导入的常量）时，
        # 保留能还原的部分，把缺的那段写成占位符，比整条丢弃有用。
        if left is not None:
            return left + "{" + ast.unparse(node.right) + "}", True
        if right is not None:
            return "{" + ast.unparse(node.left) + "}" + right, True
        return None, False

    if isinstance(node, ast.Call):
        func = node.func
        # Template("...") / string.Template("...")
        func_name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if func_name == "Template" and node.args:
            return _string_value(node.args[0], names, seen)

        # "...".join([...])，风格定义常用这个形状。
        if (
            func_name == "join"
            and isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Constant)
            and isinstance(func.value.value, str)
            and node.args
            and isinstance(node.args[0], (ast.List, ast.Tuple))
        ):
            sep = func.value.value
            parts: list[str] = []
            dynamic = False
            for elt in node.args[0].elts:
                text, dyn = _string_value(elt, names, seen)
                if text is None:
                    return None, False
                parts.append(text)
                dynamic = dynamic or dyn
            return sep.join(parts), dynamic

    return None, False


def _collect_from_module(path: Path, source: str) -> tuple[list[Entry], list[Builder], list[Temperature]]:
    rel = _rel(path)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [], [], []

    entries: list[Entry] = []
    names: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            names[node.target.id] = node.value

    seen_texts: set[str] = set()

    def add(node: ast.AST, line: int, name: str, extra_names: dict[str, ast.AST] | None = None) -> None:
        merged = names if not extra_names else {**names, **extra_names}
        text, dynamic = _string_value(node, merged)
        if text is None or len(text.strip()) < MIN_CHARS:
            return
        if re.match(r"^(?:https?|wss?)://", text.strip()):
            return
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest in seen_texts:
            return
        seen_texts.add(digest)
        entries.append(Entry(rel, line, name, text, dynamic))

    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
            for target in targets:
                if isinstance(target, ast.Name):
                    _expand_assignment(node.value, target.id, node.lineno, add, path)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            _expand_assignment(node.value, node.target.id, node.lineno, add, path)

    # 函数内部的提示词变量（`prompt_text = (...)`）。模块级赋值已经在上面的
    # 循环里处理过，这里跳过同一行，避免重复。
    module_lines = {
        node.lineno for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            if node.lineno in module_lines:
                continue
            for target in node.targets:
                if isinstance(target, ast.Name) and LOCAL_PROMPT_NAME_RE.search(target.id):
                    add(node.value, node.lineno, target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            if node.lineno not in module_lines and LOCAL_PROMPT_NAME_RE.search(node.target.id):
                add(node.value, node.lineno, node.target.id)

    builders: list[Builder] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and BUILDER_NAME_RE.search(node.name):
            doc = (ast.get_docstring(node) or "").strip().splitlines()
            builders.append(Builder(rel, node.lineno, node.name, doc[0].strip() if doc else ""))
            # 构建器里的 return 常量就是最终文本的一部分。分支出多个 return 时逐条列出。
            # 函数内赋值先收集成局部名表，`base` / `_no_draw` 这类局部变量才能展开。
            assigned: list[tuple[int, str, ast.AST]] = []
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign):
                    for target in sub.targets:
                        if isinstance(target, ast.Name):
                            assigned.append((sub.lineno, target.id, sub.value))
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub.value:
                    assigned.append((sub.lineno, sub.target.id, sub.value))
            assigned.sort()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    local = {n: v for ln, n, v in assigned if ln <= sub.lineno}
                    add(sub.value, sub.lineno, f"{node.name}()", local)

            # `PromptComposer.compose(sections)` 的每一节也是一个独立提示词段。
            # EPUB 的三个构建器就是这种形状：没有字面量 return，正文全在列表里。
            local_all = {n: v for ln, n, v in assigned}
            for sub in ast.walk(node):
                if not (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "compose"
                    and sub.args
                ):
                    continue
                arg = sub.args[0]
                if isinstance(arg, ast.Name):
                    arg = local_all.get(arg.id, arg)
                if not isinstance(arg, (ast.List, ast.Tuple)):
                    continue
                for elt in arg.elts:
                    if not (isinstance(elt, ast.Tuple) and len(elt.elts) == 2):
                        continue
                    label, _ = _string_value(elt.elts[0], local_all)
                    add(elt.elts[1], elt.lineno, f"{node.name}() [{label or '?'}]", local_all)

    # 工具描述也是发给模型的文本，只是形状是 ToolDef(description=...)。
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ToolDef"):
            continue
        tool_name = ""
        desc_node = None
        desc_line = node.lineno
        if node.args:
            tool_name, _ = _string_value(node.args[0], names)
            if len(node.args) > 1:
                desc_node = node.args[1]
        for kw in node.keywords:
            if kw.arg == "name":
                value, _ = _string_value(kw.value, names)
                tool_name = value or tool_name
            if kw.arg == "description":
                desc_node = kw.value
                desc_line = kw.lineno
        if desc_node is not None:
            add(desc_node, desc_line, f'TOOL_PROMPT["{tool_name}"]')

    # 模块里至少有一个提示词条目，才保留这个文件。判据放在所有抽取之后：
    # 工具描述与构建器 return 也是提示词，只看顶层常量会漏掉 chat.py 这类文件。
    if not any(name_has_prompt(e.name) for e in entries):
        entries = []

    temps: list[Temperature] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg != "temperature":
                continue
            if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, (int, float)):
                call = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                temps.append(Temperature(rel, node.lineno, call, float(kw.value.value)))

    return entries, builders, temps


def name_has_prompt(name: str) -> bool:
    base = name.split("(", 1)[0].split("[", 1)[0]
    return (
        bool(PROMPT_NAME_RE.search(base) or LOCAL_PROMPT_NAME_RE.search(base))
        and base not in EXCLUDE_NAMES
        and not EXCLUDE_NAME_RE.search(base)
    )


def _expand_assignment(value, name: str, line: int, add, path: Path) -> None:
    """把 dict / list 拆成逐条 entry，其余按单个常量处理。"""
    if not name_has_prompt(name):
        return

    if isinstance(value, ast.Dict):
        for key, val in zip(value.keys, value.values):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                add(val, key.lineno or line, f'{name}["{key.value}"]')
        return

    if isinstance(value, (ast.List, ast.Tuple)):
        for i, elt in enumerate(value.elts):
            add(elt, elt.lineno or line, f"{name}[{i}]")
        return

    add(value, line, name)


def _prompt_files() -> list[Path]:
    files: list[Path] = []
    for path in sorted(BACKEND.rglob("prompts/*.md")):
        files.append(path)
    return files


def _source_version() -> tuple[str, str]:
    init = BACKEND / "generation" / "prompts" / "__init__.py"
    version = "?"
    fingerprint = "?"
    if init.exists():
        tree = ast.parse(init.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                target = node.targets[0].id
                if target in ("PROMPT_VERSION", "PROMPT_FINGERPRINT"):
                    text, _ = _string_value(node.value)
                    if target == "PROMPT_VERSION":
                        version = text or "?"
                    else:
                        fingerprint = text or "?"
    return version, fingerprint


def _fence(text: str) -> str:
    longest = 0
    for match in re.finditer(r"`+", text):
        longest = max(longest, len(match.group(0)))
    return "`" * max(3, longest + 1)


def _entry_markdown(entry: Entry) -> str:
    fence = _fence(entry.text)
    form = "运行时拼接" if entry.dynamic else "字面量"
    return (
        f"#### `{entry.name}`\n\n"
        f"- 形态：{form}\n"
        f"- 字符数：{len(entry.text)}\n"
        f"- 内容指纹：`{hashlib.sha256(entry.text.encode('utf-8')).hexdigest()[:8]}`\n\n"
        f"{fence}text\n{entry.text}\n{fence}\n"
    )


def render() -> str:
    entries: list[Entry] = []
    builders: list[Builder] = []
    temps: list[Temperature] = []

    for path in sorted(BACKEND.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        e, b, t = _collect_from_module(path, source)
        entries.extend(e)
        builders.extend(b)
        temps.extend(t)

    md_files = _prompt_files()
    version, fingerprint = _source_version()

    lines: list[str] = []
    lines.append("# LiMo 提示词清单\n")
    lines.append(
        "> 本文件由 `python scripts/gen-prompts-inventory.py` 从源码生成，不要手工编辑。\n"
        "> 改完提示词后重新生成；`--check` 发现文档与源码不一致时 exit 1。\n"
        "> 这里只列文本与位置。为什么这样写、哪一版改了什么，见源码注释与 git 历史；\n"
        "> 跨模块的判断性约束见 [patterns.md](patterns.md)。\n"
    )
    lines.append(f"- 提示词版本：`{version}`")
    lines.append(f"- 文本指纹：`{fingerprint}`")
    lines.append(f"- 字面量条目：{len(entries)}")
    lines.append(f"- 提示词文件：{len(md_files)}")
    lines.append(f"- 运行时构建器：{len(builders)}")
    lines.append("")
    lines.append("## 一、源码里的提示词文本\n")

    current = None
    for entry in sorted(entries, key=lambda e: (e.path, e.line, e.name)):
        if entry.path != current:
            current = entry.path
            lines.append(f"### `{current}`\n")
        lines.append(_entry_markdown(entry))

    lines.append("## 二、提示词文件\n")
    lines.append(
        "这些文件本身就是纯文本，直接打开即可读，这里只登记位置与指纹，不复制正文。\n"
    )
    for path in md_files:
        text = path.read_text(encoding="utf-8")
        first = next((line.strip() for line in text.splitlines() if line.strip()), "")
        lines.append(f"### `{_rel(path)}`\n")
        lines.append(f"- 字符数：{len(text)}")
        lines.append(f"- 内容指纹：`{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}`")
        lines.append(f"- 首行：{first}\n")

    lines.append("## 三、运行时构建器\n")
    lines.append(
        "最终发给模型的文本由这些函数拼装，字面量只是零件。按文件与行号查看实现。\n"
    )
    lines.append("| 文件 | 函数 | 说明 |")
    lines.append("|---|---|---|")
    for builder in sorted(builders, key=lambda b: (b.path, b.line)):
        doc = builder.doc.replace("|", "\\|")
        lines.append(f"| `{builder.path}` | `{builder.name}` | {doc} |")
    lines.append("")

    lines.append("## 四、温度参数\n")
    lines.append(
        "只列源码里写成数字字面量的 `temperature=`。运行时算出来的值不在表内。\n"
    )
    lines.append("| 文件 | 调用 | 值 |")
    lines.append("|---|---|---:|")
    for temp in sorted(temps, key=lambda t: (t.path, t.line)):
        lines.append(f"| `{temp.path}` | `{temp.call}` | {temp.value:g} |")
    lines.append("")

    return "\n".join(lines)


def _selftest() -> int:
    source = '''
PROMPT_A = "第一句提示词，长度足够进入清单。"
PROMPT_B = (
    "第二句"
    "提示词，也足够长。"
)
PROMPT_C = f"动态拼接的提示词 {PROMPT_A}"
PROMPT_E = f"动态 {unknown_name}"
PROMPT_D = "...".join(["xxxxxxxxxxxxxxxxxxxx", "yyyyyyyyyyyyyyyyyyyy"])
NOT_A_TEXT = "这是一段普通字符串，没有提示词名字。"
'''
    entries, _, _ = _collect_from_module(Path("sample.py"), source)
    by_name = {e.name: e for e in entries}
    assert "PROMPT_A" in by_name
    assert by_name["PROMPT_B"].text == "第二句提示词，也足够长。"
    assert by_name["PROMPT_C"].text == "动态拼接的提示词 第一句提示词，长度足够进入清单。"
    assert by_name["PROMPT_C"].dynamic is False
    assert by_name["PROMPT_E"].dynamic is True
    assert by_name["PROMPT_D"].text == ("x" * 20) + "..." + ("y" * 20)
    assert "NOT_A_TEXT" not in by_name
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stdout", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()

    text = render()
    if args.stdout:
        sys.stdout.write(text)
        return 0

    if args.check:
        current = OUT_PATH.read_text(encoding="utf-8") if OUT_PATH.exists() else ""
        if current != text:
            print(f"{_rel(OUT_PATH)} 已过期，运行 python scripts/gen-prompts-inventory.py 重新生成", file=sys.stderr)
            return 1
        print(f"{_rel(OUT_PATH)} 与源码一致")
        return 0

    OUT_PATH.write_text(text, encoding="utf-8", newline="\n")
    print(f"已生成 {_rel(OUT_PATH)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
