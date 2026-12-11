"""独立规划截图的正文落点、转录时间和组合关系；程序按计划插图。"""

import json
import logging
import re
from pathlib import Path

from app.llm.errors import CancelledError
from app.generation.prompts.screenshot import SCREENSHOT_PLAN_INSTRUCTION
from app.services.video_screenshots import timestamp
from app.utils.screenshot_marker import extract_screenshot_timestamps

logger = logging.getLogger(__name__)


def _paragraphs(content: str) -> list[dict]:
    paragraphs = []
    fence = None
    in_block = False
    for match in re.finditer(r"\S[\s\S]*?(?=\n[ \t]*\n|\Z)", content):
        text = match.group()
        for line in text.splitlines():
            stripped = line.lstrip()
            if stripped.startswith(("```", "~~~")):
                token = stripped[:3]
                fence = None if fence == token else token if fence is None else fence
            if fence is None:
                if "<!-- limo-block:" in line:
                    in_block = True
                if "<!-- /limo-block -->" in line:
                    in_block = False
        if fence is None and not in_block and text.strip():
            paragraphs.append({"id": len(paragraphs) + 1, "text": text, "offset": match.end()})
    return paragraphs


def _candidates(raw_text: str, video_path) -> list[dict]:
    selection = Path(str(video_path) + ".selection.json") if video_path else None
    if selection and selection.is_file():
        rows = json.loads(selection.read_text(encoding="utf-8")).get("steps", [])
        return [{"time": row["time"], "text": row["text"], "group": row.get("card", "")}
                for row in rows]
    try:
        rows = json.loads(raw_text).get("segments", [])
    except (ValueError, AttributeError):
        rows = []
    rows = [row for row in rows if isinstance(row.get("start"), (float, int)) and row.get("text")]
    # 长视频也覆盖全片，候选仅用于定位讲解，不声称已看过画面。
    if len(rows) > 128:
        rows = [rows[round(i * (len(rows) - 1) / 127)] for i in range(128)]
    result = []
    for row in rows:
        start, end = row["start"], row.get("end")
        # 讲解开始时常仍在切画面或播放图表动画，取句末前少许，仍限于转录区间。
        at = max(start, end - 0.2) if isinstance(end, (int, float)) and end > start else start
        result.append({"time": round(at, 1), "text": str(row["text"])[:160]})
    return result


def _range_candidates(raw_text: str):
    try:
        rows = json.loads(raw_text).get("segments", [])
    except (ValueError, AttributeError):
        rows = []
    rows = [row for row in rows if isinstance(row.get("start"), (int, float))
            and isinstance(row.get("end"), (int, float)) and row["end"] > row["start"] and row.get("text")]
    sampled = rows if len(rows) <= 128 else [rows[round(i * (len(rows) - 1) / 127)] for i in range(128)]
    return rows, [{"start": row["start"], "end": row["end"], "text": str(row["text"])[:160]} for row in sampled]


async def plan_screenshots(llm, content: str, raw_text: str, formats, usage: dict,
                           video_path=None, cancel_event=None) -> str:
    if "screenshot" not in (formats or []):
        return content
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("操作已取消")
    if re.search(r"!\[[^\]]*\]\(assets/(?:screenshot_|screenshot-card-|subtitle-montage-)", content):
        return content
    # 兼容旧提示词残留的标记，统一由这一份计划插入，避免重复截图。
    for marker, _ in extract_screenshot_timestamps(content):
        content = content.replace(marker, "")
    content = re.sub(r"<!--\s*/?limo-screenshot-group[^>]*-->", "", content)
    combine = "screenshot_card" in formats
    segments, range_candidates = _range_candidates(raw_text) if combine else ([], [])
    candidates = range_candidates if combine else _candidates(raw_text, video_path)
    paragraphs = _paragraphs(content)
    if not candidates or not paragraphs:
        return content + "\n\n> 原片截图未生成：没有可用的时间轴或正文落点，请核对转录后重试。\n"
    request = {
        "paragraphs": [{"id": p["id"], "text": p["text"]} for p in paragraphs],
        "candidates": [{"id": i + 1, **row} for i, row in enumerate(candidates)],
        "combine": combine,
    }
    collected = {}
    try:
        response = await llm.call(
            SCREENSHOT_PLAN_INSTRUCTION
            + json.dumps(request, ensure_ascii=False),
            max_tokens=1800, max_continuations=0, disable_thinking=True,
            cancel_event=cancel_event, on_usage=collected.update,
        )
        response = response.strip()
        if response.startswith("```"):
            response = response.split("\n", 1)[-1].removesuffix("```").strip()
        plan = json.loads(response)
        if combine:
            ranges = plan["ranges"]
            if not isinstance(ranges, list):
                raise ValueError("来源范围计划格式无效")
            if not ranges:
                return content + "\n\n> 原片截图未生成：未找到可对应的来源论述范围。\n"
            insertions = {}
            for item in ranges:
                paragraph, first, last = item["paragraph"], item["start_candidate"], item["end_candidate"]
                if (type(paragraph) is not int or not 1 <= paragraph <= len(paragraphs)
                        or type(first) is not int or type(last) is not int or not 1 <= first <= last <= len(candidates)):
                    raise ValueError("来源范围引用无效")
                start, end = candidates[first - 1]["start"], candidates[last - 1]["end"]
                payload = {"start": start, "end": end, "title": str(item.get("title") or "")[:100],
                           "segments": [row for row in segments if row["start"] < end and row["end"] > start]}
                encoded = json.dumps(payload, ensure_ascii=False).replace("-->", "--\\u003e")
                marker = f"<!-- limo-source-range: {encoded} -->"
                offset = paragraphs[paragraph - 1]["offset"]
                insertions.setdefault(offset, []).append(marker)
            for offset, markers in sorted(insertions.items(), reverse=True):
                content = content[:offset] + "\n\n" + "\n\n".join(markers) + content[offset:]
            logger.info("原片论述范围规划完成：ranges=%d", len(ranges))
            return content
        shots = plan["shots"]
        if not isinstance(shots, list):
            raise ValueError("截图计划格式无效")
        if not shots:
            reason = str(plan.get("reason") or "规划器未找到合适的截图节点")[:180].replace("\n", " ")
            return content + f"\n\n> 原片截图未生成：{reason}。\n"
        groups = {}
        for index, shot in enumerate(shots):
            paragraph, candidate = shot["paragraph"], shot["candidate"]
            if (type(paragraph) is not int or not 1 <= paragraph <= len(paragraphs)
                    or type(candidate) is not int or not 1 <= candidate <= len(candidates)):
                raise ValueError("截图计划引用了不存在的段落或时间")
            group = str(shot.get("group") or "").replace("-->", "").replace("\n", " ")[:100]
            key = ("group", group) if request["combine"] and group else ("single", index)
            groups.setdefault(key, []).append({
                "paragraph": paragraph, "time": candidates[candidate - 1]["time"],
                "caption": str(shot.get("caption") or candidates[candidate - 1]["text"]).replace("\n", " ")[:200],
            })
        insertions = {}
        for key, frames in groups.items():
            frames.sort(key=lambda frame: frame["time"])
            block = "\n\n".join(f"{frame['caption']}\n\n*Screenshot-[{timestamp(frame['time'])}]" for frame in frames)
            if key[0] == "group" and len(frames) >= 2:
                block = f"<!-- limo-screenshot-group: {key[1]} -->\n{block}\n<!-- /limo-screenshot-group -->"
            offset = paragraphs[max(frame["paragraph"] for frame in frames) - 1]["offset"]
            insertions.setdefault(offset, []).append(block)
        for offset, blocks in sorted(insertions.items(), reverse=True):
            content = content[:offset] + "\n\n" + "\n\n".join(blocks) + content[offset:]
        if request["combine"] and not any(key[0] == "group" and len(value) > 1 for key, value in groups.items()):
            content += "\n\n> 本次截图按单图展示，未规划相关画面组合。\n"
        logger.info("原片截图规划完成：shots=%d groups=%d", len(shots), len(groups))
        return content
    except CancelledError:
        raise
    except Exception as exc:
        logger.warning("原片截图规划失败：%s", exc)
        return content + "\n\n> 原片截图未生成：截图规划失败，正文已保留，请重试。\n"
    finally:
        for key, value in collected.items():
            usage[key] = usage.get(key, 0) + value
