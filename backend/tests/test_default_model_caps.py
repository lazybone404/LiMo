"""默认模型的能力位不能被丢掉 —— 「场景默认」与「llm 兜底」两条路都要有。

判据：
1. 没设 `scene_models.generate` 时，`resolve_llm_config` 仍要按 `llm` 里的
   provider/model 去 `llm_models` 预设查能力位（默认 deepseek-flash 带 reasoning）；
2. `LLMService(config)` 不传 model_id 时，`supports_reasoning` 必须为真；
3. 解析到 enabled_models 条目时，能力位以**那一条**为准（用户可手工编辑），
   不能被预设覆盖。

这三条钉的是同一个真实故障：生成侧不传 model_id 时，能力位缺省成 `["text"]`，
前端按 enabled_models 判定「支持思考」并下发 `reasoning_effort`，后端却记
「模型不支持，档位未生效」—— 两边都不报错，用户只看到一条没有模型名的 warning。
"""
from app.core.config import _sync_enabled_model_caps
from app.core.model_resolver import resolve_llm_config
from app.llm.service import LLMService

_PRESET = {
    "llm_models": {
        "deepseek": [
            {"id": "deepseek-flash", "capabilities": ["text", "image", "reasoning", "document"]},
        ],
    },
}

_DEFAULT_CFG = {
    **_PRESET,
    "llm": {"provider": "deepseek", "model": {"deepseek": "deepseek-flash"}},
}


def test_resolve_llm_config_fills_preset_caps_without_scene_default():
    cfg = resolve_llm_config(_DEFAULT_CFG)
    assert "reasoning" in cfg.get("capabilities", []), cfg
    assert "document" in cfg.get("capabilities", []), cfg


def test_llm_service_default_deepseek_supports_reasoning():
    svc = LLMService(_DEFAULT_CFG)
    assert svc.provider == "deepseek"
    assert svc.model == "deepseek-flash"
    assert svc.supports_reasoning


def test_enabled_model_caps_win_over_preset():
    cfg = {
        **_PRESET,
        "llm": {"provider": "deepseek", "model": {"deepseek": "deepseek-flash"}},
        "scene_models": {"generate": 7},
        # 用户手工把 reasoning 去掉、加了 image：enabled_models 才是这一层的
        # 可编辑真相源，预设只用于「没解析到条目」时的兜底。
        "enabled_models": [{"id": 7, "provider_id": "deepseek",
                            "model_name": "deepseek-flash",
                            "capabilities": ["text", "image"]}],
        "providers": [{"id": "deepseek", "api_key": "sk-test", "base_url": ""}],
    }
    got = resolve_llm_config(cfg, None, scene="generate")
    assert got.get("provider") == "deepseek"
    assert got.get("capabilities") == ["text", "image"], got
    assert not LLMService(cfg).supports_reasoning


def test_enabled_model_gets_caps_added_by_newer_preset():
    """老用户已启用的条目要吃到预设后来新增的能力位（reasoning/document）。"""
    cfg = {"enabled_models": [
        {"id": 1, "provider_id": "deepseek", "model_name": "deepseek-flash",
         "capabilities": ["text"]},
    ]}
    _sync_enabled_model_caps(cfg)
    caps = set(cfg["enabled_models"][0]["capabilities"])
    assert {"reasoning", "document"} <= caps, caps


def test_enabled_model_image_flag_is_not_forced_back():
    """image 是唯一有 UI 开关的能力位：用户取消后不能被预设回填。"""
    cfg = {"enabled_models": [
        {"id": 1, "provider_id": "deepseek", "model_name": "deepseek-flash",
         "capabilities": ["text"]},
    ]}
    _sync_enabled_model_caps(cfg)
    assert "image" not in cfg["enabled_models"][0]["capabilities"]


def test_enabled_model_custom_entry_untouched():
    cfg = {"enabled_models": [
        {"id": 9, "provider_id": "custom", "model_name": "my-model",
         "capabilities": ["text"]},
    ]}
    _sync_enabled_model_caps(cfg)
    assert cfg["enabled_models"][0]["capabilities"] == ["text"]
