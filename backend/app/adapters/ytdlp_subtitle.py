"""通用字幕兜底 —— 用 yt-dlp 取字幕，不下载音视频。

平台专用接口（B站 player API / youtube-transcript-api）各自有失效方式：
番剧 `ep` 链接没有 BV、YouTube 的 timedtext 可能要求 PO Token、B站某些页面
形态拿不到 player 响应。yt-dlp 的提取器覆盖这些形态，且已经随核心分发。

⚠️ **只在平台专用路径拿不到字幕后调用**，不并行、不替代它们：yt-dlp 的一次
extract 约 2–5 秒，而专用接口通常 <1 秒；把它放前面会让所有有字幕的视频变慢。
"""
from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

#: 选轨优先级。人工字幕池先于自动字幕池；池内按这个前缀顺序匹配。
_LANG_PRIORITY = ("zh", "en", "ja")
_FORMAT_ORDER = ("vtt", "srt", "json3")


def _pick_from_pool(pool: dict) -> tuple[str, str, str] | None:
    for want in _LANG_PRIORITY:
        for lang, entries in pool.items():
            if str(lang).lower().startswith(want):
                for ext in _FORMAT_ORDER:
                    for e in entries or []:
                        if e.get("ext") == ext and e.get("url"):
                            return lang, ext, e["url"]
    # 人工池里没有中/英/日：任何语言的人工轨仍优先于自动轨
    for lang, entries in pool.items():
        for ext in _FORMAT_ORDER:
            for e in entries or []:
                if e.get("ext") == ext and e.get("url"):
                    return lang, ext, e["url"]
    return None


def _pick_track(info: dict) -> tuple[str, str, str] | None:
    """返回 `(language, ext, url)`；人工轨优先，其次自动轨。"""
    return (_pick_from_pool(info.get("subtitles") or {})
            or _pick_from_pool(info.get("automatic_captions") or {}))


def _parse_timed_text(text: str) -> list[dict]:
    """VTT / SRT → segments。只认 `-->` 行，其余（头、序号、样式）跳过。"""
    segments: list[dict] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        time_line = next((ln for ln in lines if "-->" in ln), "")
        if not time_line:
            continue
        m = re.search(
            r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*"
            r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})", time_line)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        # 序号只出现在 `-->` 之前的首行；内容是纯数字（年份/编号）时必须保留
        content = " ".join(lines[lines.index(time_line) + 1:])
        content = re.sub(r"<[^>]+>", "", content).strip()
        if content:
            segments.append({"start": round(start, 2), "end": round(end, 2),
                             "text": content})
    return segments


def _parse_json3(data: dict) -> list[dict]:
    segments = []
    for ev in data.get("events") or []:
        text = "".join(s.get("utf8", "") for s in (ev.get("segs") or [])).strip()
        if not text or "tStartMs" not in ev:
            continue
        start = ev["tStartMs"] / 1000
        end = start + (ev.get("dDurationMs") or 0) / 1000
        segments.append({"start": round(start, 2), "end": round(end, 2), "text": text})
    return segments


def fetch_subtitles(url: str, headers: dict, proxy: str = "") -> dict | None:
    """用 yt-dlp 的元数据结果取一条字幕轨；没有可用字幕返回 None。"""
    try:
        import yt_dlp
    except ImportError:  # 打包版必有；源码环境缺依赖时安静回退
        return None

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "http_headers": headers,
    }
    if proxy:
        opts["proxy"] = proxy
    with tempfile.TemporaryDirectory(prefix="limo_subs_") as tmp:
        opts["outtmpl"] = str(Path(tmp) / "%(id)s.%(ext)s")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001 —— 兜底失败就回退 ASR，不抛
            logger.info("yt-dlp 字幕探测失败（回退 ASR）: %s", str(e)[:160])
            return None
    if not isinstance(info, dict):
        return None

    picked = _pick_track(info)
    if not picked:
        logger.info("yt-dlp 也没有可用字幕: %s", url[:80])
        return None
    lang, ext, track_url = picked

    try:
        resp = requests.get(track_url, headers=headers, timeout=20)
        resp.raise_for_status()
        # ⚠️ 不能用 resp.text：`text/vtt` 不带 charset 时 requests 按 ISO-8859-1
        # 解码，中日韩字幕会变成乱码；时间轴仍是 ASCII，切段照样成功 —— 乱码正文
        # 被当成有效结果保存，零报错。
        text = resp.content.decode("utf-8-sig", errors="replace")
        if ext == "json3":
            segments = _parse_json3(json.loads(text))
        else:
            segments = _parse_timed_text(text)
    except (requests.RequestException, ValueError) as e:
        logger.info("yt-dlp 字幕下载/解析失败（回退 ASR）: %s", str(e)[:160])
        return None

    if not segments:
        return None
    logger.info("yt-dlp 字幕直拉成功: %s lang=%s %d段", url[:60], lang, len(segments))
    return {
        "language": lang,
        "full_text": " ".join(s["text"] for s in segments),
        "segments": segments,
        "source": "ytdlp_subtitle",
        "title": info.get("title") or "",
        "cover_url": info.get("thumbnail") or "",
        "uploader": info.get("uploader") or "",
    }
