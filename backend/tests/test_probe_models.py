"""scripts/probe-models.py 的纯函数单测（不联网、不读配置）。

覆盖：
1. `_normalize` 认 Moonshot 这类结构化字段（context_length / supports_*_in）；
2. `compare` 的 A/B/C 三类；
3. **只报 live 多出来的能力位** —— live 没标某位可能只是端点不返回，反过来
   预设多标一位才值得人看一眼。这条是报告可信度的关键：把「端点不返回」
   报成「预设多标」会让每次探测都刷一屏假问题。
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

_SCRIPT = ROOT / "scripts" / "probe-models.py"
_spec = importlib.util.spec_from_file_location("probe_models", _SCRIPT)
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def test_normalize_moonshot_fields():
    got = probe._normalize({
        "id": "kimi-k3",
        "context_length": 1048576,
        "supports_image_in": True,
        "supports_video_in": True,
        "supports_reasoning": True,
    })
    assert got["id"] == "kimi-k3"
    assert got["context_window"] == 1048576
    assert got["capabilities"] == ["image", "video", "reasoning"]


def test_normalize_unknown_shape_still_keeps_id():
    assert probe._normalize({"id": "plain"}) == {"id": "plain"}


def test_compare_new_gone_and_field_diff():
    presets = [
        {"id": "a", "context_window": 100, "capabilities": ["text"]},
        {"id": "gone", "context_window": 1},
    ]
    live = [
        {"id": "a", "context_window": 200, "capabilities": ["text", "reasoning"]},
        {"id": "new", "context_window": 300},
    ]
    got = probe.compare(presets, live)
    assert [m["id"] for m in got["new"]] == ["new"]
    assert [m["id"] for m in got["gone"]] == ["gone"]
    assert got["field_diffs"] == [{
        "id": "a",
        "fields": {"context_window": [100, 200], "capabilities_live_extra": ["reasoning"]},
    }]


def test_compare_does_not_report_live_missing_caps_as_preset_extra():
    """live 没返回能力位 ≠ 预设多标。反向误报会让报告失去区分力。"""
    got = probe.compare(
        [{"id": "a", "capabilities": ["text", "image"]}],
        [{"id": "a"}],
    )
    assert got["field_diffs"] == []


def test_compare_equal_is_clean():
    got = probe.compare(
        [{"id": "a", "context_window": 100, "capabilities": ["text"]}],
        [{"id": "a", "context_window": 100, "capabilities": ["text"]}],
    )
    assert got == {"new": [], "gone": [], "field_diffs": []}


# ── OpenRouter / LiteLLM 元数据 ──────────────────────────────

def test_index_openrouter_normalizes_modalities_and_reasoning():
    payload = {"data": [{
        "id": "openai/gpt-test",
        "context_length": 1050000,
        "architecture": {"input_modalities": ["text", "image", "file"]},
        "supported_parameters": ["reasoning_effort", "tools"],
    }, {
        "id": "openai/gpt-test:free",   # 计费变体，不参与
        "context_length": 1,
    }]}
    idx = probe.index_openrouter(payload)
    assert set(idx) == {"openai/gpt-test"}
    entry = idx["openai/gpt-test"]
    assert entry["context_window"] == 1050000
    assert entry["capabilities"] == ["image", "reasoning"]
    assert entry["file_input"] is True


def test_index_litellm_maps_capability_flags():
    payload = {"anthropic/claude-x": {
        "max_input_tokens": 200000,
        "supports_vision": True,
        "supports_reasoning": True,
        "supports_pdf_input": True,
    }}
    idx = probe.index_litellm(payload)
    entry = idx["anthropic/claude-x"]
    # max_input_tokens 不是总窗口，单独存；能力位只收 image（reasoning 是候选）
    assert entry["max_input_tokens"] == 200000
    assert entry["capabilities"] == ["image"]
    assert entry["reasoning_candidate"] is True
    assert entry["file_input"] is True


def test_lookup_prefers_explicit_prefix_then_unique_suffix():
    idx = {"openai/gpt-x": {"context_window": 100},
           "azure/gpt-y": {"context_window": 200}}
    assert probe.lookup_openrouter(idx, "openai", "gpt-x")["context_window"] == 100
    # 前缀表没有的 key，但后缀唯一 → 可用；两个候选一律不猜
    assert probe.lookup_litellm(idx, "openai", "gpt-y")["context_window"] == 200
    assert probe.lookup_litellm(idx, "openai", "nope") is None


def test_anthropic_dash_ids_match_dotted_source_ids():
    """Anthropic 直连用连字符、聚合源用点号；不做映射会误报「源里没有」。"""
    idx = {"anthropic/claude-opus-5.5": {"context_window": 1000000}}
    assert probe.lookup_openrouter(idx, "anthropic", "claude-opus-5-5") is idx["anthropic/claude-opus-5.5"]
    assert probe.lookup_litellm(idx, "anthropic", "claude-opus-5-5") is idx["anthropic/claude-opus-5.5"]


def test_metadata_diffs_reports_context_caps_and_file_candidate():
    presets = [{"id": "deepseek-flash", "context_window": 1000000,
                "capabilities": ["text", "image"]}]
    or_idx = {"deepseek/deepseek-flash": {
        "context_window": 1048576, "capabilities": ["image", "reasoning"],
        "reasoning_candidate": True, "file_input": True,
    }}
    llm_idx = {"deepseek/deepseek-flash": {
        "max_input_tokens": 1048576, "capabilities": ["image"],
        "reasoning_candidate": True, "file_input": False,
    }}
    rows = probe.metadata_diffs("deepseek", presets, or_idx, llm_idx)
    assert len(rows) == 1
    fields = rows[0]["fields"]
    # 只有 OpenRouter 的 context_length 参与总窗口比较；LiteLLM 的 max_input 不混入
    assert fields["context_window"] == {"preset": 1000000, "openrouter": 1048576}
    assert fields["capabilities_extra"] == {"openrouter": ["reasoning"]}
    assert fields["reasoning_candidate"] == {"openrouter": True, "litellm": True}
    assert fields["file_input_candidate"] == {"openrouter": True}


def test_metadata_diffs_clean_when_equal():
    presets = [{"id": "m", "context_window": 100, "capabilities": ["text", "image"]}]
    src = {"p/m": {"context_window": 100, "capabilities": ["image"], "file_input": False}}
    assert probe.metadata_diffs("openai", presets, src, src) == []
