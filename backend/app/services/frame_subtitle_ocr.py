"""Available readers and OCR calls for the frame-subtitle action."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw

from app.core.config import build_engine_models
from app.core.provider_defaults import provider_requires_api_key
from app.core.registry import EngineRegistry
from app.engines.credentials import apply_provider_credentials
from app.llm import LLMService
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
        if self.vision:
            return await self._read_sheet(frames, cancel)
        file = work / "crop.png"
        frames[0].image.save(file)
        kwargs = {"cancel_event": cancel} if self.id.startswith("plugin:") else {
            "model_name": self.model_name,
        }
        result = await asyncio.to_thread(self.engine.run, str(file), **kwargs)
        return [((getattr(result, "text", "") or "").strip(),
                 getattr(result, "confidence", None) or None)]

    async def _read_sheet(self, frames: list[SubtitleFrame], cancel) -> list[tuple[str, None]]:
        gutter = 26
        rows = Image.new("RGB", (max(frame.image.width for frame in frames) + gutter,
                                sum(max(frame.image.height, 28) + 8 for frame in frames)), "white")
        draw = ImageDraw.Draw(rows)
        y = 0
        for i, frame in enumerate(frames, start=1):
            draw.text((3, y + 7), str(i), fill="black")
            rows.paste(frame.image, (gutter, y))
            y += max(frame.image.height, 28) + 8
        buffer = io.BytesIO()
        rows.save(buffer, format="PNG")
        uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        prompt = (
            f"逐行抄录图片中第 1 到 {len(frames)} 行的画面字幕，忽略台标、界面文字和左侧编号。"
            '只输出 JSON 对象，例如 {"1":"字幕原文","2":""}。看不清或无字幕用空字符串，禁止补写。'
        )
        text = (await self.vision.call(prompt, image_urls=[uri], max_tokens=2048,
                                      max_continuations=0, cancel_event=cancel)).strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].removesuffix("```").strip()
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("视觉模型没有返回有效字幕字典")
        return [(value.strip() if isinstance(value := data.get(str(i)), str) else "", None)
                for i in range(1, len(frames) + 1)]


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
