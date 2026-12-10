"""按时间点提取真实原帧，合成可读的截图卡。"""

from __future__ import annotations

import io
import os
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def timestamp(seconds: float) -> str:
    minutes, remainder = divmod(seconds, 60)
    return f"{int(minutes):02d}:{remainder:04.1f}".removesuffix(".0")


def frame_image(video: str | Path, at: float) -> Image.Image:
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(at), "-i", str(video),
         "-frames:v", "1", "-vf", "scale=1920:1920:force_original_aspect_ratio=decrease",
         "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
        capture_output=True, check=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    with Image.open(io.BytesIO(result.stdout)) as image:
        return image.convert("RGB")


def card_image(frames: list[tuple[Image.Image, str]], title: str = "") -> Image.Image:
    """横屏纵排，竖屏最多三列，保持画面比例。"""
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    font = ImageFont.truetype(str(font_path), 24) if font_path.is_file() else ImageFont.load_default(size=24)
    portrait = all(image.height > image.width for image, _ in frames)
    columns = min(3, len(frames)) if portrait else 1
    tile_width = 480 if portrait else min(1920, max(image.width for image, _ in frames))
    resized = [ImageOps.contain(image, (tile_width, 1920)) for image, _ in frames]
    characters_per_line = max(12, tile_width // 26)
    captions = [[caption[start:start + characters_per_line]
                 for start in range(0, len(caption), characters_per_line)] for _, caption in frames]
    tile_height = max(image.height + 24 + max(1, len(lines)) * 30
                      for image, lines in zip(resized, captions))
    rows = (len(frames) + columns - 1) // columns
    title_lines = [title[start:start + characters_per_line] for start in range(0, len(title), characters_per_line)]
    header = len(title_lines) * 36 + 12 if title else 0
    card = Image.new("RGB", (columns * (tile_width + 24) + 24, rows * (tile_height + 24) + 24 + header), "#f2f4f7")
    draw = ImageDraw.Draw(card)
    for row, line in enumerate(title_lines):
        draw.text((24, 18 + row * 36), line, fill="#26374d", font=font)
    for index, (image, lines) in enumerate(zip(resized, captions)):
        x = 24 + (index % columns) * (tile_width + 24)
        y = 24 + header + (index // columns) * (tile_height + 24)
        card.paste(image, (x + (tile_width - image.width) // 2, y))
        for row, line in enumerate(lines):
            draw.text((x, y + image.height + 12 + row * 30), line,
                      fill="#26374d", font=font)
    return card
