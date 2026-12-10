"""厂商设置保存、用途绑定和实际模型解析的一致性。"""

from copy import deepcopy
import asyncio
import json
from threading import Lock
from types import SimpleNamespace

import pytest

from app.core.config import DEFAULT_CONFIG, build_engine_models
from app.core.errors import AppError
from app.core.registry import EngineRegistry
from app.engines.credentials import apply_provider_credentials
from app.engines.ocr import DashScopeOCREngine
from app.routers import model
from app.services.frame_subtitle_ocr import subtitle_readers
from app.llm import LLMService


@pytest.fixture
def config(monkeypatch):
    cfg = deepcopy(DEFAULT_CONFIG)
    monkeypatch.setattr(model, "_save_cfg", lambda _: None)
    monkeypatch.setattr(EngineRegistry, "_stores", {})
    return cfg


def test_provider_address_only_is_saved_and_used(config, monkeypatch):
    saved = []
    monkeypatch.setattr(model, "_save_cfg", lambda cfg: saved.append(deepcopy(cfg)))
    config["engine_providers"] = [{"id": "dashscope", "api_key": "new-key"}]
    model.update_engine_provider(
        "dashscope", model.UpdateEngineProviderBody(base_url="https://example.test/v1"),
        None, config, Lock(),
    )
    engine = apply_provider_credentials(DashScopeOCREngine(api_key="old-key"), config, "dashscope")
    assert saved[0]["engine_providers"][0]["base_url"] == engine.base_url == "https://example.test/v1"
    assert engine.api_key == "new-key"


def test_scene_partial_save_preserves_other_scenes(config):
    config["enabled_models"] = [{"id": 3, "capabilities": ["text"]}]
    config["scene_models"] = {"generate": 1, "image_process": 2}
    model.set_scene_models(model.SceneBindData(chat=3), None, config, Lock())
    assert config["scene_models"] == {"generate": 1, "image_process": 2, "chat": 3}
    with pytest.raises(AppError):
        model.set_scene_models(model.SceneBindData(image_process=3), None, config, Lock())
    assert config["scene_models"]["image_process"] == 2


def test_cleared_provider_key_does_not_reuse_loaded_key(config):
    config["engine_providers"] = [{"id": "dashscope", "api_key": ""}]
    config["cloud"] = {}
    engine = apply_provider_credentials(DashScopeOCREngine(api_key="old-key"), config, "dashscope")
    assert engine.api_key == ""


def test_binding_array_roundtrip_and_invalid_batch_is_atomic(config):
    entries = [m for m in build_engine_models(config) if m["category"] == "ocr"]
    ids = [m["id"] for m in entries[:2]]
    model.set_engine_bindings(model.EngineBindData(bindings={"ocr": ids}), None, config, Lock())
    assert config["engine_bindings"]["ocr"] == ids
    assert model.get_engine_bindings(None, config)["ocr"] == ids[0]
    original = deepcopy(config["engine_bindings"])
    with pytest.raises(AppError):
        model.set_engine_bindings(
            model.EngineBindData(bindings={"ocr": ids[1], "asr": ids[0]}), None, config, Lock(),
        )
    assert config["engine_bindings"] == original


def test_registered_plugin_is_bindable_and_dispatcher_is_hidden(config):
    EngineRegistry.register("ocr", "local-test", SimpleNamespace(capabilities=["ocr"]))
    EngineRegistry.register("ocr", "dashscope-ocr", DashScopeOCREngine(api_key="test-key"))
    entries = build_engine_models(config)
    assert not any(m["model_name"] == "dashscope-ocr" for m in entries)
    plugin = next(m for m in entries if m["model_name"] == "local-test")
    model.set_engine_bindings(model.EngineBindData(bindings={"ocr": plugin["id"]}), None, config, Lock())
    assert model.get_engine_bindings(None, config)["ocr"] == plugin["id"]


def test_catalog_reports_capabilities_of_actual_cloud_engine(config):
    EngineRegistry.register("ocr", "dashscope-ocr", DashScopeOCREngine(api_key="test-key"))
    entries = model.list_engine_models(None, config)
    clouds = [entry for entry in entries if entry["category"] == "ocr" and entry["provider_id"] == "dashscope"]
    assert clouds and all("image" in entry["capabilities"] for entry in clouds)


@pytest.mark.parametrize("existing", [False, True])
def test_startup_ocr_default_uses_snapshot_and_preserves_existing_binding(config, monkeypatch, tmp_path, existing):
    from app.engines import init_engines
    monkeypatch.setenv("LIMO_CONFIG", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("LIMO_SECRETS", str(tmp_path / "secrets.bin"))
    config["data_dir"] = str(tmp_path)
    config["cloud"]["dashscope"] = "test-key"
    if existing:
        chosen = next(entry for entry in build_engine_models(config) if entry["model_name"] == "qwen3.5-ocr")
        config["engine_bindings"]["ocr"] = [chosen["id"]]
    else:
        config["engine_bindings"].pop("ocr", None)
    init_engines(config)
    binding = model.get_engine_bindings(None, config)["ocr"]
    actual = next(entry for entry in build_engine_models(config) if entry["id"] == binding)
    assert actual["model_name"] == ("qwen3.5-ocr" if existing else "qwen-vl-ocr-2025-11-20")


def test_frame_reader_identity_changes_with_binding(config):
    config["cloud"] = {"dashscope": "test-key"}
    EngineRegistry.register("ocr", "dashscope-ocr", DashScopeOCREngine(api_key="test-key"))
    config["scene_models"] = {}
    entries = [m for m in build_engine_models(config) if m["category"] == "ocr" and m["provider_id"] == "dashscope"]
    config["engine_bindings"]["ocr"] = [entries[0]["id"]]
    first = subtitle_readers(config)[0]
    config["engine_bindings"]["ocr"] = [entries[1]["id"]]
    second = subtitle_readers(config)[0]
    assert first.id != second.id
    assert first.model_name != second.model_name
    assert second.model_name in second.label


def test_resolve_fallback_masks_key(config):
    config["llm"]["api_key"] = "sk-example-secret-123456"
    result = model.resolve_model(-1, None, config)
    assert result["api_key"] != config["llm"]["api_key"]


@pytest.mark.parametrize("address,expected", [
    ("https://dashscope.aliyuncs.com", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    ("https://dashscope-intl.aliyuncs.com/api/v1", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
    ("https://workspace.cn-beijing.maas.aliyuncs.com", "https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"),
    ("https://proxy.example/v1", "https://proxy.example/v1"),
])
def test_ocr_uses_protocol_endpoint_without_mutating_provider(config, address, expected):
    config["engine_providers"] = [{"id": "dashscope", "base_url": address, "api_key": "current"}]
    registered = DashScopeOCREngine(api_key="old")
    current = apply_provider_credentials(registered, config, "dashscope")
    assert current.base_url == expected
    assert current.api_key == "current"
    assert registered.api_key == "old"
    assert config["engine_providers"][0]["base_url"] == address


@pytest.mark.parametrize("with_callback", [False, True])
def test_mixed_reasoning_chunk_keeps_json_body(with_callback):
    async def run():
        llm = LLMService({"llm": {"provider": "dashscope", "model": {"dashscope": "qwen3.7-plus"}}})

        async def create(**_):
            async def stream():
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                    reasoning_content="核对图片", content='{"1":'), finish_reason=None)], usage=None)
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                    reasoning_content=None, content='"A123"}'), finish_reason="stop")], usage=None)
            return stream()

        llm._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        thoughts = []

        async def on_reasoning(text):
            thoughts.append(text)

        result = "".join([chunk async for chunk in llm.stream("识别图片", on_reasoning=on_reasoning if with_callback else None)])
        assert json.loads(result) == {"1": "A123"}
        assert thoughts == (["核对图片"] if with_callback else [])

    asyncio.run(run())
