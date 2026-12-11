"""Detect subtitle bands and select stable subtitle images before OCR."""

from __future__ import annotations

import json
import math
import os
import subprocess
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageFilter

from app.llm.errors import CancelledError

WINDOW_SECONDS = 60
SAMPLE_FPS = 4


@dataclass(frozen=True)
class BandWindow:
    start: float
    end: float
    top: float
    bottom: float
    low_confidence: bool


@dataclass(frozen=True)
class SubtitleFrame:
    start: float
    end: float
    image: Image.Image
    low_confidence: bool


def _creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def media_info(path: Path) -> tuple[float, int, int]:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=15, creationflags=_creation_flags(),
    )
    data = json.loads(probe.stdout)
    stream = data["streams"][0]
    duration = float(data["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("无法读取视频时长")
    return duration, int(stream["width"]), int(stream["height"])


def _frames(path: Path, size: tuple[int, int], fps: int, cancel, *,
            gray: bool = False, start: float = 0, length: float | None = None
            ) -> Iterator[Image.Image]:
    width, height = size
    pixel_format, image_mode = ("gray", "L") if gray else ("rgb24", "RGB")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(path)]
    if length is not None:
        command += ["-t", str(length)]
    command += ["-an", "-sn", "-vf", f"fps={fps},scale={width}:{height}",
                "-pix_fmt", pixel_format, "-f", "rawvideo", "pipe:1"]
    frame_bytes = width * height * (1 if gray else 3)
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=_creation_flags()) as proc:
        try:
            while not cancel.is_set():
                data = proc.stdout.read(frame_bytes)
                if not data:
                    if proc.wait() != 0:
                        raise ValueError("视频抽帧失败")
                    return
                if len(data) != frame_bytes:
                    raise ValueError("视频抽帧不完整")
                yield Image.frombytes(image_mode, size, data)
            raise CancelledError("操作已取消")
        finally:
            if proc.poll() is None:
                proc.kill()


def _profile(samples: list[np.ndarray], height: int) -> tuple[np.ndarray, int, bool]:
    changes = []
    static_edges = []
    for i, current in enumerate(samples):
        gray = Image.fromarray(current)
        blurred = np.asarray(gray.filter(ImageFilter.GaussianBlur(1.3)))
        edges = np.abs(current.astype(np.int16) - blurred) > 22
        static_edges.append(edges.mean(axis=1))
        if i:
            active = np.abs(current.astype(np.int16) - samples[i - 1]) > 38
            if 0.0005 < active.mean() < 0.14:
                changes.append((active & edges).mean(axis=1))

    rows = changes or static_edges
    width = max(4, round(height * 0.055))
    if not rows:
        return np.zeros(height - width + 1), width, True
    score = np.mean(np.clip(rows, 0, 0.09), axis=0)
    scores = np.convolve(score, np.ones(width) / width, mode="valid")
    return scores, width, len(changes) < 2


def detect_windows(path: Path, duration: float, width: int, height: int, cancel,
                   *, window_seconds: float = WINDOW_SECONDS) -> list[BandWindow]:
    """先在整片样本中确定字幕带，后续窗口固定使用同一位置。"""
    scale = min(320 / width, 320 / height)
    sample_w, sample_h = max(16, round(width * scale)), max(16, round(height * scale))
    win = min(window_seconds, max(6, math.ceil(duration / 2)))
    step = math.ceil(win)
    sample = []
    profiles = []
    text_rows = []
    for frame in _frames(path, (sample_w, sample_h), 1, cancel, gray=True, length=duration):
        center = np.asarray(frame)[:, sample_w // 4:3 * sample_w // 4]
        sample.append(center)
        blurred = np.asarray(Image.fromarray(center).filter(ImageFilter.GaussianBlur(1.3)))
        strokes = (center > 190) & (center.astype(np.int16) - blurred > 25)
        text_rows.append(strokes.mean(axis=1))
        if len(sample) == step:
            profiles.append(_profile(sample, sample_h))
            sample = []
    if sample:
        profiles.append(_profile(sample, sample_h))
    count = math.ceil(duration / step)
    profiles = profiles[:count]
    while len(profiles) < count:
        profiles.append(_profile([], sample_h))

    # 字幕位置整片固定，作品和软件界面的局部变化不能逐窗改变字幕框。
    band_height = max(4, round(sample_h * 0.033))
    fixed = None
    if text_rows:
        changing = np.std(text_rows, axis=0) > 0.001
        score = np.convolve(np.mean(text_rows, axis=0) * changing,
                            np.ones(band_height) / band_height, mode="valid")
        if score.max() >= 0.012:
            fixed = int(np.argmax(score))
    if fixed is None:
        # 深色字幕沿用边缘检测，但按全片共同支持的位置一次定位。
        scores = [score for score, _, weak in profiles if not weak and score.max() > 0]
        if not scores:
            raise ValueError("未找到可靠的固定字幕区域，请改用语音转录或导入 SRT。")
        band_height = profiles[0][1]
        fixed = int(np.argmax(np.median(scores, axis=0)))
    pad = max(2, round(sample_h * 0.018))
    top = max(0, fixed - pad) / sample_h
    bottom = min(sample_h, fixed + band_height + pad) / sample_h
    windows = [BandWindow(i * step, min((i + 1) * step, duration), top, bottom, False)
               for i in range(count)]
    return windows


def _mask(img: Image.Image) -> Image.Image:
    g = img.convert("L")
    return ImageChops.difference(g, g.filter(ImageFilter.GaussianBlur(1.2))).point(
        lambda value: 255 if value > 19 else 0)


def _fingerprint(mask: Image.Image) -> np.ndarray:
    return np.asarray(mask.resize((32, 8), Image.Resampling.BILINEAR)) > 30


def _grows(previous, current) -> bool:
    if not previous or not current:
        return False
    a, b, c, d = previous
    x, y, z, w = current
    ow, nw = c - a, z - x
    return (ow > 0 and 1.09 * ow < nw <= 3.5 * ow and
            abs(y - b) <= 5 and abs(w - d) <= 5 and
            (abs(x - a) <= 9 or abs((x + z) - (a + c)) <= 15))


def select_frames(path: Path, window: BandWindow, width: int, height: int, cancel,
                  *, merge_growing: bool = True
                  ) -> Iterator[SubtitleFrame]:
    """OCR 可合并逐字增长；拼图保留文字变化，避免相似句被缩略指纹吞并。"""
    scale = min(1, 960 / max(width, height))
    size = max(16, round(width * scale)), max(16, round(height * scale))
    top = round(window.top * size[1])
    bottom = max(top + 1, round(window.bottom * size[1]))
    previous = previous_box = best_image = None
    first = length = best_score = 0
    for i, frame in enumerate(_frames(path, size, SAMPLE_FPS, cancel, start=window.start,
                                     length=window.end - window.start)):
        crop = frame.crop((0, top, size[0], bottom))
        mask = _mask(crop)
        bits = (_fingerprint(mask) if merge_growing else
                np.asarray(mask.crop((round(size[0] * .2), 0, round(size[0] * .8), mask.height))) > 30)
        box = mask.getbbox()
        tolerance = 10
        if not merge_growing:
            tolerance = .005 * max(1, np.count_nonzero(bits | previous)) if previous is not None else 0
        same = previous is not None and np.count_nonzero(bits != previous) <= tolerance
        if not same and not (merge_growing and _grows(previous_box, box)):
            if length >= 2 and best_image is not None:
                yield SubtitleFrame(window.start + first / SAMPLE_FPS, window.start + i / SAMPLE_FPS,
                                    best_image, window.low_confidence)
            first, length, best_score, best_image = i, 0, 0, None
        strength = float(np.asarray(mask).mean())
        if strength > max(best_score, 1.25):
            best_score, best_image = strength, crop
        previous, previous_box = bits, box
        length += 1
    if length >= 2 and best_image is not None:
        yield SubtitleFrame(window.start + first / SAMPLE_FPS,
                            min(window.end, window.start + (first + length) / SAMPLE_FPS),
                            best_image, window.low_confidence)


def window_metadata(windows: list[BandWindow]) -> list[dict]:
    return [asdict(window) for window in windows]
