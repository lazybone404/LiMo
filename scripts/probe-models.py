#!/usr/bin/env python3
"""用厂商 `/models` + 公共元数据源核对预设 —— 产出可审阅的差异，不自动改配置。

用法::

    python scripts/probe-models.py                 # 厂商 /models + OpenRouter + LiteLLM
    python scripts/probe-models.py --provider deepseek
    python scripts/probe-models.py --metadata-only # 无厂商 Key 也能跑（公共源）
    python scripts/probe-models.py --no-metadata   # 只查厂商 /models
    python scripts/probe-models.py --json          # 机器可读
    python scripts/probe-models.py --no-proxy      # 代理软件没开时直连
    python scripts/probe-models.py --openrouter-file X.json --litellm-file Y.json

代理：读应用的 `fetch.proxy` / `fetch.proxy_bypass`（与后端启动同一条规则），
境外厂商走代理、国内直连域名豁免；`--no-proxy` 跳过代理。

定位（先读这段）:
    与 `check-models.py` **互补，不替代**：
      · check-models.py 拉 models.dev，覆盖面广但更新滞后、口径混用；
      · 本脚本问厂商 `/models`（该渠道真实在售 id），并用 OpenRouter / LiteLLM
        的公共目录补上下文、输入模态、思考参数。三类来源回答的问题不同：
          - 厂商 `/models`：这个渠道有没有它；
          - OpenRouter：总上下文、image/video/file 模态、是否支持 reasoning_effort；
          - LiteLLM：image/video 模态、是否认 thinking（较弱信号）。
    产出仍是「问题」：A 类只是候选新模型，B 类可能只是端点不列历史模型；
    **不自动改 DEFAULT_CONFIG**。能力位（尤其 document）仍以官方页为准。

安全:
    Key 从 `load_config()` 读取（与后端同一入口，含 DPAPI 回填），**不打印、不落盘**。
    公共元数据源不需要 Key；无 Key 的厂商只跳过 `/models` 那一段。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import DEFAULT_CONFIG, load_config  # noqa: E402
from app.core.net import configure_proxy_from_config  # noqa: E402
from app.core.provider_defaults import default_base_url  # noqa: E402
from app.core.url_utils import api_root  # noqa: E402
from app.routers.model import _get_providers  # noqa: E402

# 这些厂商的 /models 不是 OpenAI Bearer 形态；留空表示走默认 Bearer。
_ANTHROPIC_HEADERS = {
    "x-api-key": "",  # 运行时填入
    "anthropic-version": "2023-06-01",
}


def _provider_map(config: dict) -> dict[str, dict]:
    """id → {base_url, api_key}。用与后端相同的补全逻辑（含内置厂商）。"""
    return {p["id"]: p for p in _get_providers(config)}


def _base_url(entry: dict, provider_id: str) -> str:
    return (entry.get("base_url") or default_base_url(provider_id) or "").strip()


def fetch_models(base_url: str, api_key: str, provider_id: str,
                 timeout: float = 20.0) -> tuple[list[dict], str]:
    """GET {root}/models → 归一化条目；失败返回 ([], 原因)。"""
    import requests

    root = api_root(base_url)
    url = f"{root}/models"
    headers = {"Accept": "application/json", "User-Agent": "LiMo-probe-models"}
    if provider_id == "anthropic":
        headers.update(_ANTHROPIC_HEADERS)
        headers["x-api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        r = requests.get(url, headers=headers, timeout=timeout)
    except requests.RequestException as e:
        return [], f"请求失败：{str(e)[:160]}"
    if r.status_code != 200:
        body = (r.text or "").strip().replace("\n", " ")[:160]
        return [], f"HTTP {r.status_code}：{body}"
    try:
        data = r.json()
    except ValueError:
        return [], "响应不是 JSON"
    raw = data.get("data") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raw = data.get("models") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return [], "响应里没有 data/models 列表"
    return [_normalize(e) for e in raw if isinstance(e, dict)], ""


def _normalize(entry: dict) -> dict:
    """把各家的字段名收成同一形状；认不出的字段一律忽略（不猜）。"""
    mid = str(entry.get("id") or entry.get("name") or "")
    meta: dict[str, Any] = {"id": mid}
    if not mid:
        return meta
    for src, dst in (
        ("display_name", "display"), ("name", "display"),
        ("context_length", "context_window"), ("context_window", "context_window"),
        ("max_context_length", "context_window"),
    ):
        if entry.get(src) not in (None, "") and dst not in meta:
            meta[dst] = entry[src]
    caps: list[str] = []
    if entry.get("supports_image_in") or entry.get("supports_vision"):
        caps.append("image")
    if entry.get("supports_video_in"):
        caps.append("video")
    if entry.get("supports_reasoning") or entry.get("supports_thinking"):
        caps.append("reasoning")
    if caps:
        meta["capabilities"] = caps
    return meta


def compare(presets: list[dict], live: list[dict]) -> dict:
    """A 新增 / B 预设有 live 无 / C 可核对字段不一致。"""
    by_live = {m["id"]: m for m in live if m.get("id")}
    by_preset = {m["id"]: m for m in presets if m.get("id")}
    new = [m for mid, m in by_live.items() if mid not in by_preset]
    gone = [m for mid, m in by_preset.items() if mid not in by_live]
    diffs = []
    for mid, pm in by_preset.items():
        lm = by_live.get(mid)
        if not lm:
            continue
        row: dict[str, Any] = {"id": mid, "fields": {}}
        if lm.get("context_window") is not None and pm.get("context_window") is not None:
            try:
                if int(lm["context_window"]) != int(pm["context_window"]):
                    row["fields"]["context_window"] = [pm["context_window"], lm["context_window"]]
            except (TypeError, ValueError):
                pass
        lc = set(lm.get("capabilities") or [])
        pc = set(pm.get("capabilities") or [])
        # 只报 live **多出来**的能力：live 没标某位可能只是端点不返回，
        # 反过来预设多标一位才是需要人看一眼的。
        extra = sorted(lc - pc)
        if extra:
            row["fields"]["capabilities_live_extra"] = extra
        if row["fields"]:
            diffs.append(row)
    return {"new": new, "gone": gone, "field_diffs": diffs}


# ── 公共元数据源（无需厂商 Key）────────────────────────────────
#
# 与厂商 `/models` 互补：后者回答「这个渠道有没有这个模型」，这些源回答
# 「这个模型的上下文/模态/是否认 thinking 参数大概是什么」。
# ⚠️ 它们都是**聚合数据**，只用来产生候选；`document`（OpenAI file 块）仍以
# 直连渠道 + 官方页为准 —— OpenRouter 的 `file` 模态不等于我们认 file 块。
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
LITELLM_URL = ("https://raw.githubusercontent.com/BerriAI/litellm/main/"
               "model_prices_and_context_window.json")

# LiMo provider → 各聚合源的前缀，**显式映射不猜**。
# 映射错会把另一家的同名模型当成我们的（上下文/能力全错，且报告看起来正常）。
_OPENROUTER_PREFIX = {
    "openai": ("openai",),
    "anthropic": ("anthropic",),
    "google": ("google",),
    "deepseek": ("deepseek",),
    "dashscope": ("qwen", "alibaba"),
    "zhipu": ("z-ai", "zhipuai"),
    "moonshot": ("moonshotai", "moonshot"),
}
_LITELLM_PREFIX = {
    "openai": ("openai", "azure"),
    "anthropic": ("anthropic",),
    "google": ("gemini", "vertex_ai", "google"),
    "deepseek": ("deepseek",),
    "dashscope": ("dashscope", "alibaba", "qwen"),
    "zhipu": ("zhipu", "z-ai"),
    "moonshot": ("moonshot",),
}


def fetch_json(url: str, timeout: float = 20.0) -> tuple[Any, str]:
    """GET → JSON；失败返回 (None, 原因)。"""
    import requests

    try:
        r = requests.get(url, timeout=timeout,
                         headers={"Accept": "application/json",
                                  "User-Agent": "LiMo-probe-models"})
    except requests.RequestException as e:
        return None, f"请求失败：{str(e)[:160]}"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}：{(r.text or '').strip()[:160]}"
    try:
        return r.json(), ""
    except ValueError:
        return None, "响应不是 JSON"


def index_openrouter(payload: Any) -> dict[str, dict]:
    """`/api/v1/models` → {id: 归一化元数据}。"""
    rows = payload.get("data") if isinstance(payload, dict) else payload
    out: dict[str, dict] = {}
    if not isinstance(rows, list):
        return out
    for m in rows:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "")
        if not mid or ":" in mid:      # :free/:batch 是同一模型的计费变体
            continue
        arch = m.get("architecture") or {}
        inputs = arch.get("input_modalities") or []
        params = m.get("supported_parameters") or []
        caps = []
        if "image" in inputs:
            caps.append("image")
        if "video" in inputs:
            caps.append("video")
        # ⚠️ LiMo 的 `reasoning` 位判据是「认 OpenAI 的 `reasoning_effort` 参数」，
        # 不是「模型会思考」。只认 supported_parameters 里的 `reasoning_effort`；
        # 只有 `reasoning` 的记成候选，不混进直接可采用的位。
        if "reasoning_effort" in params:
            caps.append("reasoning")
        top = m.get("top_provider") or {}
        ctx = m.get("context_length") or top.get("context_length")
        out[mid] = {
            "context_window": int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None,
            "capabilities": caps,
            "reasoning_candidate": "reasoning" in params,
            # 候选信号，**不当作 LiMo 的 document 位**
            "file_input": "file" in inputs,
        }
    return out


def index_litellm(payload: Any) -> dict[str, dict]:
    """LiteLLM cost map → {原始 key: 归一化元数据}。"""
    out: dict[str, dict] = {}
    if not isinstance(payload, dict):
        return out
    for key, m in payload.items():
        if not isinstance(m, dict):
            continue
        caps = []
        if m.get("supports_vision"):
            caps.append("image")
        if m.get("supports_video_input") or m.get("supports_video"):
            caps.append("video")
        # `supports_reasoning` 只说明「会思考」，不保证认 reasoning_effort →
        # 记候选，不直接采用。
        ctx = m.get("max_input_tokens")
        out[key] = {
            # ⚠️ `max_input_tokens` 是**最大输入**，不是总窗口（Qwen4 Max 官方
            # 991,808 输入 / 1M 总窗口）。故不把它当 context_window 参与比较。
            "max_input_tokens": int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None,
            "capabilities": caps,
            "reasoning_candidate": bool(m.get("supports_reasoning")),
            "file_input": bool(m.get("supports_pdf_input")),
        }
    return out


def _alias_candidates(provider: str, model_id: str) -> list[str]:
    """同一模型在各源的写法差异（只处理已核实的模式，不模糊匹配）。

    Anthropic 官方 API 用连字符（`claude-opus-5-5`），OpenRouter / LiteLLM 用
    点号（`claude-opus-5.5`）。不做这层映射时，Anthropic 永远显示「两个源都
    没有这些模型」——看起来像数据缺失，其实是 id 写法不同。
    """
    out = [model_id]
    if provider == "anthropic" and model_id.startswith("claude-"):
        import re
        alt = re.sub(r"-(\d+)-(\d+)$", r"-\1.\2", model_id)
        if alt != model_id:
            out.append(alt)
    return out


def lookup_openrouter(index: dict[str, dict], provider: str, model_id: str) -> dict | None:
    for mid in _alias_candidates(provider, model_id):
        for prefix in _OPENROUTER_PREFIX.get(provider, ()):
            if f"{prefix}/{mid}" in index:
                return index[f"{prefix}/{mid}"]
    return None


def lookup_litellm(index: dict[str, dict], provider: str, model_id: str) -> dict | None:
    candidates = _alias_candidates(provider, model_id)
    for mid in candidates:
        for prefix in _LITELLM_PREFIX.get(provider, ()):
            if f"{prefix}/{mid}" in index:
                return index[f"{prefix}/{mid}"]
    # 前缀表没覆盖时退回「后缀唯一命中」；多个候选一律不猜。
    for mid in candidates:
        hits = [v for k, v in index.items() if k.rsplit("/", 1)[-1] == mid]
        if len(hits) == 1:
            return hits[0]
    return None


def metadata_diffs(provider: str, presets: list[dict],
                   openrouter: dict[str, dict], litellm: dict[str, dict]) -> list[dict]:
    """逐模型对比预设与两个元数据源；只返回**有差异**的行。"""
    rows: list[dict] = []
    for pm in presets:
        mid = str(pm.get("id") or "")
        if not mid:
            continue
        om = lookup_openrouter(openrouter, provider, mid)
        lm = lookup_litellm(litellm, provider, mid)
        fields: dict[str, dict] = {}
        preset_ctx = pm.get("context_window")
        for src, meta in (("openrouter", om), ("litellm", lm)):
            if not meta:
                continue
            # 只有 OpenRouter 的 context_length 是**总窗口**；LiteLLM 的
            # max_input_tokens 是最大输入，两者不是同一口径，不能互比。
            ctx = meta.get("context_window") if src == "openrouter" else None
            if ctx and preset_ctx and int(ctx) != int(preset_ctx):
                fields.setdefault("context_window", {"preset": preset_ctx})[src] = ctx
            extra = sorted(set(meta.get("capabilities") or []) - set(pm.get("capabilities") or []))
            if extra:
                fields.setdefault("capabilities_extra", {})[src] = extra
            if meta.get("reasoning_candidate") and "reasoning" not in (pm.get("capabilities") or []):
                fields.setdefault("reasoning_candidate", {})[src] = True
            if meta.get("file_input") and "document" not in (pm.get("capabilities") or []):
                fields.setdefault("file_input_candidate", {})[src] = True
        if fields:
            rows.append({"provider": provider, "model": mid, "fields": fields})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="", help="只探测一个厂商 id")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--no-proxy", action="store_true",
                    help="忽略配置里的代理（代理软件没开时用）")
    ap.add_argument("--no-metadata", action="store_true",
                    help="只查厂商 /models，不拉 OpenRouter / LiteLLM 元数据")
    ap.add_argument("--metadata-only", action="store_true",
                    help="只拉公共元数据（无需厂商 Key），不查厂商 /models")
    ap.add_argument("--openrouter-file", help="离线 OpenRouter JSON")
    ap.add_argument("--litellm-file", help="离线 LiteLLM cost map JSON")
    args = ap.parse_args()

    try:
        config = load_config()
    except Exception as e:  # noqa: BLE001 —— 脚本自身出错用 2
        print(f"读取配置失败：{e}", file=sys.stderr)
        return 2

    # 与后端启动同一条代理规则：境外厂商走 fetch.proxy，国内直连域名自动豁免。
    # 不调这一句时脚本一律直连 —— 应用里刷新模型正常、脚本却超时，两条链结论不同。
    if not args.no_proxy:
        configure_proxy_from_config(config)

    providers = _provider_map(config)
    presets_all = DEFAULT_CONFIG.get("llm_models", {})
    targets = [args.provider] if args.provider else list(presets_all)
    report: list[dict] = []

    # ── 公共元数据（不需要厂商 Key）──
    openrouter: dict[str, dict] = {}
    litellm: dict[str, dict] = {}
    meta_status: dict[str, str] = {}
    if not args.no_metadata:
        if args.openrouter_file:
            try:
                openrouter = index_openrouter(
                    json.loads(Path(args.openrouter_file).read_text(encoding="utf-8")))
                meta_status["openrouter"] = f"离线 {len(openrouter)} 条"
            except (OSError, ValueError) as e:
                meta_status["openrouter"] = f"读取失败：{e}"
        else:
            payload, err = fetch_json(OPENROUTER_URL, timeout=args.timeout)
            if err:
                meta_status["openrouter"] = err
            else:
                openrouter = index_openrouter(payload)
                meta_status["openrouter"] = f"{len(openrouter)} 条"
        if args.litellm_file:
            try:
                litellm = index_litellm(
                    json.loads(Path(args.litellm_file).read_text(encoding="utf-8")))
                meta_status["litellm"] = f"离线 {len(litellm)} 条"
            except (OSError, ValueError) as e:
                meta_status["litellm"] = f"读取失败：{e}"
        else:
            payload, err = fetch_json(LITELLM_URL, timeout=args.timeout)
            if err:
                meta_status["litellm"] = err
            else:
                litellm = index_litellm(payload)
                meta_status["litellm"] = f"{len(litellm)} 条"

    if not args.metadata_only:
        for pid in targets:
            presets = presets_all.get(pid)
            if not isinstance(presets, list):
                report.append({"provider": pid, "status": "skip", "reason": "预设里没有这个厂商"})
                continue
            entry = providers.get(pid) or {}
            base = _base_url(entry, pid)
            key = str(entry.get("api_key") or "")
            if not base:
                report.append({"provider": pid, "status": "skip", "reason": "没有 base_url"})
                continue
            if not key:
                report.append({"provider": pid, "status": "skip", "reason": "没有配置 API Key"})
                continue
            live, err = fetch_models(base, key, pid, timeout=args.timeout)
            if err:
                report.append({"provider": pid, "status": "error", "reason": err,
                               "url": f"{api_root(base)}/models"})
                continue
            cmp = compare(presets, live)
            report.append({"provider": pid, "status": "ok", "url": f"{api_root(base)}/models",
                           "live_count": len(live), "preset_count": len(presets), **cmp})

    metadata_rows = {
        pid: metadata_diffs(pid, presets_all[pid], openrouter, litellm)
        for pid in targets if isinstance(presets_all.get(pid), list)
    }

    if args.json:
        print(json.dumps({"live": report, "metadata_sources": meta_status,
                          "metadata": metadata_rows}, ensure_ascii=False, indent=2))
    else:
        if meta_status:
            print("== 公共元数据源：" + "；".join(f"{k} {v}" for k, v in meta_status.items()))
        for r in report:
            pid, status = r["provider"], r["status"]
            if status != "ok":
                print(f"== {pid}: {status} — {r.get('reason', '')}")
                continue
            print(f"== {pid}: live {r['live_count']} / 预设 {r['preset_count']}  {r['url']}")
            if r["new"]:
                print("  A 新增（live 有、预设没有）：")
                for m in r["new"][:30]:
                    extra = f" ctx={m['context_window']}" if m.get("context_window") else ""
                    print(f"    + {m['id']}{extra}")
            if r["gone"]:
                print("  B 预设有、live 没有（可能只是端点不列历史模型）：")
                print("    - " + ", ".join(m["id"] for m in r["gone"]))
            if r["field_diffs"]:
                print("  C 字段不一致（live 值 → 预设值）：")
                for d in r["field_diffs"]:
                    print(f"    {d['id']}: {d['fields']}")
            if not (r["new"] or r["gone"] or r["field_diffs"]):
                print("  一致")
        for pid, rows in metadata_rows.items():
            if not rows:
                print(f"== {pid}: 元数据无差异（或两个源都没有这些模型）")
                continue
            print(f"== {pid}: {len(rows)} 条模型有元数据差异")
            for row in rows:
                print(f"  {row['model']}")
                for name, values in row["fields"].items():
                    preset = (f"预设={values['preset']}  " if "preset" in values else "")
                    parts = "  ".join(f"{k}={v}" for k, v in values.items() if k != "preset")
                    print(f"    {name}: {preset}{parts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
