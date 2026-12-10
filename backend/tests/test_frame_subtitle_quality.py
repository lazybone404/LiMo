import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw
import pytest

from app.services import frame_subtitle as frames
from app.services.frame_subtitle_ocr import SubtitleReader
from app.services.frame_subtitle_ocr import decode_sheet


def test_fixed_band_ignores_changing_middle_and_static_logo(monkeypatch):
    images = []
    rng = np.random.default_rng(42)
    for i in range(120):
        image = Image.new("L", (320, 180), 0)
        draw = ImageDraw.Draw(image)
        draw.text((90, 8), "FIXED LOGO", fill=255)
        draw.text((85, 151), "Subtitle " + str(i % 13), fill=255)
        # Dense mid-screen texture used to pull each window's crop away.
        image.paste(Image.fromarray(rng.integers(0, 170, (60, 160), dtype=np.uint8)), (80, 50))
        images.append(image)
    monkeypatch.setattr(frames, "_frames", lambda *a, **k: iter(images))
    windows = frames.detect_windows(Path("unused"), 120, 320, 180, asyncio.Event())
    assert len({(w.top, w.bottom) for w in windows}) == 1
    _, top, _, bottom = ImageDraw.Draw(images[0]).textbbox((85, 151), "Subtitle 12")
    assert windows[0].top * 180 <= top
    assert windows[0].bottom * 180 >= bottom
    assert windows[0].top > .75


def test_no_text_does_not_fall_back_to_entire_frame(monkeypatch):
    monkeypatch.setattr(frames, "_frames", lambda *a, **k: iter([Image.new("L", (320, 180))] * 10))
    with pytest.raises(ValueError, match="固定字幕区域"):
        frames.detect_windows(Path("unused"), 10, 320, 180, asyncio.Event())


def test_cloud_subtitle_uses_specialized_prompt_and_drops_empty_description(tmp_path):
    calls = []

    class Engine:
        name = "dashscope-ocr"

        def run(self, path, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text="无文字内容", confidence=None)

    async def run():
        reader = SubtitleReader("cloud:test", "test", True, engine=Engine(), model_name="test-model")
        frame = frames.SubtitleFrame(0, 1, Image.new("RGB", (320, 32)), False)
        assert await reader.read([frame], tmp_path, asyncio.Event()) == [("", None)]
    asyncio.run(run())
    assert calls == [{"model_name": "test-model", "subtitle": True}]


def test_cloud_batches_crops_and_restores_number_order(tmp_path):
    calls = []

    class Engine:
        name = "dashscope-ocr"

        def run(self, path, **kwargs):
            calls.append((Image.open(path).size, kwargs))
            return SimpleNamespace(text='{"2":"第二条","1":"第一条"}')

    async def run():
        reader = SubtitleReader("cloud:test", "test", True, batch=12, engine=Engine(), model_name="ocr")
        items = [frames.SubtitleFrame(i, i + 1, Image.new("RGB", (320, 32)), False) for i in range(2)]
        assert await reader.read(items, tmp_path, asyncio.Event()) == [("第一条", None), ("第二条", None)]
    asyncio.run(run())
    assert calls == [((346, 80), {"model_name": "ocr", "subtitle": True, "subtitle_rows": 2})]


def test_sheet_missing_number_is_not_silently_saved():
    with pytest.raises(ValueError, match="编号"):
        decode_sheet('{"1":"第一条"}', 2)


def test_invalid_cloud_batch_is_split_without_reordering(tmp_path):
    calls = []

    class Engine:
        name = "dashscope-ocr"

        def run(self, path, **kwargs):
            calls.append(kwargs.get("subtitle_rows", 1))
            if kwargs.get("subtitle_rows"):
                return SimpleNamespace(text='{"1":"unescaped "quote""}')
            image = Image.open(path)
            return SimpleNamespace(text=str(image.getpixel((0, 0))[0]), confidence=None)

    async def run():
        reader = SubtitleReader("cloud:test", "test", True, batch=12, engine=Engine())
        items = [frames.SubtitleFrame(i, i + 1, Image.new("RGB", (320, 32), (i, 0, 0)), False)
                 for i in range(2)]
        assert await reader.read(items, tmp_path, asyncio.Event()) == [("0", None), ("1", None)]
    asyncio.run(run())
    assert calls == [2, 1, 1]
