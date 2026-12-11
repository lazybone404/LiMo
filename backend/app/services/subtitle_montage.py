"""完整原帧接续字幕条；自动论述拼图和手动字幕截取共用。"""

import asyncio
import json
import logging
import os
import re
import uuid
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.services.frame_subtitle import BandWindow, _mask, detect_windows, media_info, select_frames
from app.services.video_screenshots import frame_image, timestamp

logger = logging.getLogger(__name__)
SOURCE_RANGE_RE = re.compile(r"<!-- limo-source-range: (\{[^\n]*\}) -->")


def _font(size):
    path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    return ImageFont.truetype(str(path), size) if path.is_file() else ImageFont.load_default(size=size)


def transcript_bands(segments, width=1080):
    font = _font(30)
    result = []
    previous = None
    for segment in segments:
        text = segment["text"].strip()
        if not text or text == previous:
            continue
        previous = text
        rows, line = [], ""
        draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        for char in text:
            if char == "\n" or draw.textlength(line + char, font=font) > width - 64:
                rows.append(line)
                line = "" if char == "\n" else char
            else:
                line += char
        if line:
            rows.append(line)
        image = Image.new("RGB", (width, max(1, len(rows)) * 42 + 20), "black")
        draw = ImageDraw.Draw(image)
        for i, row in enumerate(rows):
            draw.text(((width - draw.textlength(row, font=font)) / 2, 6 + i * 42), row, font=font, fill="white")
        result.append(image)
    return result


def montage_image(hero, bands, *, text_layout=False, left=0, right=0):
    width = min(1080, hero.width if hero is not None else max(image.width for image in bands))
    images = []
    if hero is not None:
        images.append(hero.resize((width, round(hero.height * width / hero.width))))
    # 首句已在完整原帧中，只拼接后续字幕，避免首句重复。
    remaining = bands[1:] if hero is not None and not text_layout else bands
    for band in remaining:
        x = round(band.width * left / 100)
        end = band.width - round(band.width * right / 100)
        cropped = band.crop((x, 0, end, band.height))
        images.append(cropped.resize((width, max(1, round(cropped.height * width / cropped.width)))))
    label_height = 36 if text_layout else 0
    result = Image.new("RGB", (width, sum(image.height for image in images) + label_height), "black")
    y = 0
    for i, image in enumerate(images):
        if text_layout and i == (1 if hero is not None else 0):
            ImageDraw.Draw(result).text((16, y + 4), "转录文字排版（非原片字幕截图）", font=_font(22), fill="#cccccc")
            y += label_height
        result.paste(image, (0, y))
        y += image.height
    return result


def saved_quote_montage(tx, root, meta, start_index, end_index, left=0, right=0):
    lines = meta["lines"][start_index:end_index + 1]
    bands = []
    for i in range(start_index, end_index + 1):
        with Image.open(root / "bands" / f"{i:05d}.png") as image:
            bands.append(image.convert("RGB"))
    source = Path(tx["sourceFilePath"]) if tx.get("sourceFilePath") else None
    hero = None
    if source is not None and source.is_file():
        first = lines[0]
        begin = float(first.get("t", first.get("start", 0)))
        end = float(first.get("until", first.get("end", begin)))
        hero = frame_image(source, max(begin, end - 0.2))
    return montage_image(hero, bands, left=left, right=right)


def _same_subtitle(previous, current):
    """容忍分散的压缩噪声；一处集中的字形变化仍保留。"""
    if previous is None or previous.shape != current.shape:
        return False
    changed, ink = current != previous, current | previous
    if not np.any(ink) or np.count_nonzero(changed) > .03 * np.count_nonzero(ink):
        return False
    # 整句差异占比很小也可能只改了一个数字，按约一个字宽检查局部变化。
    span = min(current.shape[1], max(1, current.shape[0]))
    kernel = np.ones(span)
    local_changed = np.convolve(changed.sum(axis=0), kernel, mode="valid")
    local_ink = np.convolve(ink.sum(axis=0), kernel, mode="valid")
    return not np.any(local_changed > .12 * np.maximum(local_ink, 1))


def render_source_ranges(content, video, root):
    matches = list(SOURCE_RANGE_RE.finditer(content))
    if not matches:
        return content
    duration, width, height = media_info(Path(video))
    cancel = asyncio.Event()
    region = None
    meta_file = root / "frame_subtitle.json"
    if meta_file.is_file():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        positions = {(w["top"], w["bottom"]) for w in meta.get("windows", [])}
        if len(positions) == 1:
            region = next(iter(positions))
    if region is None:
        try:
            window = detect_windows(Path(video), min(duration, 60), width, height, cancel)[0]
            # 无已确认区域时，仅采用常见的上下字幕带；不把画布中央的作品文字当字幕。
            if window.bottom - window.top <= .22 and (window.top >= .65 or window.bottom <= .3):
                region = (window.top, window.bottom)
        except ValueError:
            pass
    assets = root / "assets"
    assets.mkdir(exist_ok=True)

    def render(match):
        try:
            plan = json.loads(match[1])
            start, end = plan["start"], min(plan["end"], duration)
            if not 0 <= start < end:
                raise ValueError("论述范围超出原片")
            frames = list(select_frames(Path(video), BandWindow(start, end, *region, False), width, height, cancel,
                                        merge_growing=False)) if region else []
            if frames:
                at = max(frames[0].start, frames[0].end - .2)
                bands, previous = [], None
                for frame in frames:
                    band = frame.image
                    # 比较整条字幕带，不能为了排除背景而忽略两侧可能变化的文字。
                    bits = np.asarray(_mask(band)) > 30
                    if not _same_subtitle(previous, bits):
                        bands.append(band)
                        previous = bits
            else:
                at = min(end, start + .75)
                bands = transcript_bands(plan["segments"])
            if not bands:
                raise ValueError("该论述没有可用字幕")
            image = montage_image(frame_image(video, at), bands, text_layout=not frames)
            name = f"subtitle-montage-{uuid.uuid4().hex[:12]}.png"
            image.save(assets / name)
            label = "原片字幕拼图" if frames else "转录文字排版拼图"
            return f"![{label}](assets/{name})\n\n> 来源范围：{timestamp(start)} — {timestamp(end)}"
        except Exception as exc:
            logger.warning("原片字幕拼图失败：%s", exc)
            return "> 原片截图未生成：论述字幕拼图生成失败，请重试。"

    return SOURCE_RANGE_RE.sub(render, content)
