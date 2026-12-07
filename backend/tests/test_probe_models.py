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
