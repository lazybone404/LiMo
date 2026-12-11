"""Available readers and OCR calls for the frame-subtitle action."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw

from app.core.config import build_engine_models
from app.core.provider_defaults import provider_requires_api_key
from app.core.registry import EngineRegistry
from app.engines.credentials import apply_provider_credentials
from app.llm import LLMService
from app.llm.errors import CancelledError
from app.services.frame_subtitle import SubtitleFrame

VISION_BATCH = 12


@dataclass
class SubtitleReader:
    id: str
    label: str
    network: bool
    batch: int = 1
    engine: object | None = None
    model_name: str = ""
    vision: LLMService | None = None

    def option(self) -> dict:
        return {"id": self.id, "label": self.label, "network": self.network, "batch": self.batch}

    async def read(self, frames: list[SubtitleFrame], work: Path, cancel) -> list[tuple[str, float | None]]:
        if cancel is not None and cancel.is_set():
            raise CancelledError("操作已取消")
        if self.vision:
            return await self._read_sheet(frames, cancel)
        file = work / "crop.png"
        (subtitle_sheet(frames) if len(frames) > 1 else frames[0].image).save(file)
        kwargs = {"cancel_event": cancel} if self.id.startswith("plugin:") else {
            "model_name": self.model_name,
        }
        if getattr(self.engine, "name", "") == "dashscope-ocr":
            kwargs["subtitle"] = True
            if len(frames) > 1:
                kwargs["subtitle_rows"] = len(frames)
        result = await asyncio.to_thread(self.engine.run, str(file), **kwargs)
        text = (getattr(result, "text", "") or "").strip()
        if len(frames) > 1:
            try:
                return decode_sheet(text, len(frames))
            except (json.JSONDecodeError, ValueError):
                # OCR 有时把字幕里的引号直接放进 JSON；缩小失败批次，不能猜编号。
                logging.getLogger(__name__).warning("拼贴字幕编号解析失败，拆小重读：rows=%d", len(frames))
                middle = len(frames) // 2
                first = await self.read(frames[:middle], work, cancel)
                return first + await self.read(frames[middle:], work, cancel)
        if text in {"无文字内容", "无字幕", "未检测到字幕"}:
            text = ""
        return [(text,
                 getattr(result, "confidence", None) or None)]

    async def _read_sheet(self, frames: list[SubtitleFrame], cancel) -> list[tuple[str, None]]:
        rows = subtitle_sheet(frames)
        buffer = io.BytesIO()
        rows.save(buffer, format="PNG")
        uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        prompt = (
            f"逐行抄录图片中第 1 到 {len(frames)} 行的画面字幕，忽略台标、界面文字和左侧编号。"
            '只输出 JSON 对象，例如 {"1":"字幕原文","2":""}。看不清或无字幕用空字符串，禁止补写。'
        )
        text = (await self.vision.call(prompt, image_urls=[uri], max_tokens=2048,
                                      max_continuations=0, cancel_event=cancel)).strip()
        return decode_sheet(text, len(frames))


def subtitle_sheet(frames: list[SubtitleFrame]) -> Image.Image:
    gutter = 26
    rows = Image.new("RGB", (max(frame.image.width for frame in frames) + gutter,
                            sum(max(frame.image.height, 28) + 8 for frame in frames)), "white")
    draw = ImageDraw.Draw(rows)
    y = 0
    for i, frame in enumerate(frames, start=1):
        draw.text((3, y + 7), str(i), fill="black")
        rows.paste(frame.image, (gutter, y))
        y += max(frame.image.height, 28) + 8
    return rows


def decode_sheet(text: str, count: int) -> list[tuple[str, None]]:
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].removesuffix("```").strip()
    data = json.loads(text)
    if not isinstance(data, dict) or any(not isinstance(data.get(str(i)), str) for i in range(1, count + 1)):
        raise ValueError("拼贴字幕的编号或内容不完整，未写回转录，请重试。")
    texts = [data[str(i)].strip() for i in range(1, count + 1)]
    return [("" if text in {"无文字内容", "无字幕", "未检测到字幕"} else text, None) for text in texts]


def subtitle_readers(config: dict) -> list[SubtitleReader]:
    readers = []
    for name in EngineRegistry.list_category("ocr"):
        engine = EngineRegistry.get("ocr", name)
        if getattr(engine, "is_plugin", False) and not engine.precheck():
            readers.append(SubtitleReader(
                f"plugin:{name}", getattr(engine, "display_name", name), False, engine=engine,
            ))

    models = {model["id"]: model for model in build_engine_models(config) if model["category"] == "ocr"}
    binding = config.get("engine_bindings", {}).get("ocr") or []
    for model_id in (binding if isinstance(binding, list) else [binding]):
        entry = models.get(model_id)
        if not entry:
            continue
        provider, model = entry["provider_id"], entry["model_name"]
        name = "dashscope-ocr" if provider == "dashscope" else model
        engine = EngineRegistry.get("ocr", name)
        if engine and not getattr(engine, "is_plugin", False):
            engine = apply_provider_credentials(engine, config, provider)
            if getattr(engine, "api_key", ""):
                readers.append(SubtitleReader(
                    f"cloud:{provider}:{model_id}", f"{provider} / {model}", True,
                    batch=VISION_BATCH if name == "dashscope-ocr" else 1,
                    engine=engine, model_name=model,
                ))
                break

    scene = config.get("scene_models", {})
    model_id = scene.get("image_process") or scene.get("generate")
    if model_id:
        vision = LLMService(config, model_id=model_id)
        if vision.supports_vision and (vision.api_key or not provider_requires_api_key(vision.provider)):
            host = urlsplit(vision.base_url or "").hostname
            network = host not in {"localhost", "127.0.0.1", "::1"}
            readers.append(SubtitleReader(
                f"vision:{vision.provider}:{model_id}", f"{vision.provider} / {vision.model}",
                network, VISION_BATCH, vision=vision,
            ))
    return readers
