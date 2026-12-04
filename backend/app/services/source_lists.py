"""来源清单的落盘 —— `{data_dir}/cache/source-lists/`。

用户可能抓完清单不当场导入，隔几十分钟甚至几天再回来；清单的真相必须在这段时间
里还活着，而且不能占着内存。故落盘成 JSON 文件，localStorage 只存抓取游标。

⚠️ **`cache` 已在索引重建的跳过名单里**（`store.py` 的 `_rebuild_index`），
不会被当成文档目录。

⚠️ **写入必须 `tmp` + `os.replace`**：抓取过程中每页写一次，崩溃 / 断电留下的半个
JSON 会让「打开上次清单」直接 500；而 `json.loads` 的报错在那条路径上只会表现为
「清单没了」。

文件形状：

```json
{"savedAt": "2026-12-04T08:00:00", "complete": true,
 "source": "bili-up", "input": "https://space.bilibili.com/7773004",
 "meta": {"title": "老师好我叫何同学", "folder": "老师好我叫何同学"},
 "cursor": "17",
 "items": [{"url": "...", "title": "...", "extra": {}}]}
```

`imported` **不写进文件**：它是打开清单时由 `store.find_by_url` 实时补的。
用户后来删了文档，标记会自动变回「未导入」，不存在两份状态对不上。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

#: 清单 id 的合法形状（文件名去掉 `.json`）。来源名里的非安全字符在生成时已替换。
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

#: 超过这个年龄的文件在列清单时顺手删掉。7 天是「用户还会回来接着挑」的上界。
RETENTION_SECONDS = 7 * 24 * 3600

#: 超过这个时间没刷新，打开时提示「可能已过期」。它只管提示，不删文件。
STALE_SECONDS = 24 * 3600

SUBDIR = ("cache", "source-lists")


def cache_dir(root: Path | str) -> Path:
    base = Path(root)
    for part in SUBDIR:
        base = base / part
    return base


def make_id(source: str, input_text: str) -> str:
    """`来源名-输入哈希`。来源名只保留安全字符，输入原文不进军文件名。"""
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", source or "source").strip("-")[:40]
    digest = hashlib.sha1((input_text or "").encode("utf-8")).hexdigest()[:12]
    return f"{safe or 'source'}-{digest}"


def is_valid_id(value: str) -> bool:
    return bool(ID_RE.fullmatch(value or ""))


def write(root: Path | str, list_id: str, payload: dict) -> None:
    if not is_valid_id(list_id):
        raise ValueError(f"非法清单 id：{list_id!r}")
    d = cache_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{list_id}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / f"{list_id}.json")


def read(root: Path | str, list_id: str) -> dict | None:
    """读一份清单；id 非法 / 不存在 / 坏 JSON 一律 `None`（读路径宽）。"""
    if not is_valid_id(list_id):
        return None
    path = cache_dir(root) / f"{list_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def delete(root: Path | str, list_id: str) -> bool:
    if not is_valid_id(list_id):
        return False
    try:
        (cache_dir(root) / f"{list_id}.json").unlink()
        return True
    except OSError:
        return False


def _prune(d: Path) -> None:
    cutoff = time.time() - RETENTION_SECONDS
    for path in d.glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def list_summaries(root: Path | str) -> list[dict]:
    """最近清单的元信息（不带 items），按保存时间倒序。

    ⚠️ 清理放在这里而不是启动钩子：没人打开清单列表，就没有必要为它扫盘；
    这个调用是「用户正在看清单」的唯一时刻，顺手删过期文件最省事。
    """
    d = cache_dir(root)
    if not d.exists():
        return []
    _prune(d)

    rows: list[dict] = []
    for path in d.glob("*.json"):
        list_id = path.stem
        if not is_valid_id(list_id):
            continue
        data = read(root, list_id)
        if data is None:
            continue
        saved_at = str(data.get("savedAt") or "")
        rows.append({
            "id": list_id,
            "source": data.get("source") or "",
            "input": data.get("input") or "",
            "title": (data.get("meta") or {}).get("title") or "",
            "folder": (data.get("meta") or {}).get("folder") or "",
            "count": len(data.get("items") or []),
            "savedAt": saved_at,
            "complete": bool(data.get("complete")),
            "stale": is_stale(saved_at),
        })
    rows.sort(key=lambda r: r["savedAt"], reverse=True)
    return rows


def is_stale(saved_at: str) -> bool:
    if not saved_at:
        return True
    try:
        ts = time.mktime(time.strptime(saved_at, "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return True
    return time.time() - ts > STALE_SECONDS
