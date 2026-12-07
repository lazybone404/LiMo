#!/usr/bin/env python3
"""用各厂商自己的 `/models` 端点核对预设 —— 补 models.dev 覆盖不到的最新模型。

用法::

    python scripts/probe-models.py                 # 读本机配置里的 Key，逐个厂商探测
    python scripts/probe-models.py --provider deepseek
    python scripts/probe-models.py --json          # 机器可读
    python scripts/probe-models.py --timeout 15
    python scripts/probe-models.py --no-proxy      # 代理软件没开时直连

代理：读应用的 `fetch.proxy` / `fetch.proxy_bypass`（与后端启动同一条规则），
境外厂商走代理、国内直连域名豁免；`--no-proxy` 跳过代理。

定位（先读这段）:
    与 `check-models.py` **互补，不替代**：
      · check-models.py 拉 models.dev，覆盖面广但更新滞后、口径混用；
      · 本脚本直接问厂商 `/models`，拿到的是**该渠道当下真实在售的 id**，
        部分厂商还带结构化能力（Moonshot 的 context_length / supports_image_in /
        supports_video_in / supports_reasoning）。
    产出仍是「问题」：A 类只是候选新模型，B 类（预设有、live 没有）可能只是
    端点不列历史模型，**不自动改 DEFAULT_CONFIG**。确认后手工更新预设。

安全:
    Key 从 `load_config()` 读取（与后端同一入口，含 DPAPI 回填），**不打印、不落盘**。
    无 Key 的厂商直接跳过并标注，不发匿名请求（除本地 ollama，本次不覆盖）。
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="", help="只探测一个厂商 id")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--no-proxy", action="store_true",
                    help="忽略配置里的代理（代理软件没开时用）")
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

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
