"""
配置路由 — GET/POST /api/config
"""

import copy
import logging
import re

from fastapi import APIRouter, Request, Depends
from pydantic import BaseModel, model_validator
from typing import Optional, Any

from app.core.dependencies import get_config as get_config_dep, get_config_lock
from app.core.errors import AppError

from app.core.cookie_parser import auto_parse
from app.core.config_io import (
    save_config as _save_config, mask_sensitive, merge_sensitive,
    mask_secret_branch, merge_secret_branch,
)
from app.core.url_utils import api_root
from app.core.provider_defaults import default_base_url, provider_requires_api_key
# 代理 + 直连域名 —— 判据的唯一入口在 core/net.py（保存后立刻生效，见文件末尾）
from app.core.net import DEFAULT_BYPASS_SUFFIXES, configure_proxy

logger = logging.getLogger(__name__)
router = APIRouter()


def _mask_agent_tools(agent_tools: dict) -> dict:
    """脱敏 `agent_tools` 段里的敏感字段。

    字段清单从 `core/config_io.py::SECRET_SCALARS` 派生，**不在这里列举**。
    此前这里手写了 `tavily_api_key` 一个字段，而同一张元组早已把
    `agent_tools.search.deepseek_api_key` 列为敏感项 —— 结果同一张配置里
    Tavily 是掩码、DeepSeek 是明文，两个字段在页面上长得一模一样。
    """
    return mask_secret_branch(agent_tools, "agent_tools")


def _mask_fields(d: dict, fields: tuple[str, ...]) -> dict:
    """逐字段脱敏（值非空才动）—— 供 cloud 段这类「整块原样返回」的缺口收口。

    ⚠️ 前端**不使用** cloud 段（全仓 grep 零命中），故这里可以安全地只留结构。
    """
    out = dict(d or {})
    for k in fields:
        if out.get(k):
            out[k] = mask_sensitive(out[k])
    return out


def _summarize_parsed(platform: str, cfg: dict) -> dict | None:
    """Cookie 解析**摘要** —— 只回答「认没认出来、几个字段」，**不返回任何值**。

    ⚠️ 本端点曾原样返回 `auth.<platform>_parsed`，那里含**明文 cookies dict + netscape 全文**
    （netscape 就是把 cookie 摊成 yt-dlp 可直接用的文件内容，是最敏感的形态）。

    ⚠️ 刻意**实时派生**而不是读落盘的 `_parsed`：派生数据不该有第二个真相源 ——
    落盘那份会与 `auth.<platform>` 漂移，而它本来就随时能重算。副作用是本端点不依赖
    存储形态，将来 `_parsed` 不再落盘时这里零改动。
    """
    raw = (cfg.get("auth") or {}).get(platform, "")
    if not raw:
        return None
    parsed = auto_parse(raw)
    return {"platform": parsed["platform"], "cookieCount": len(parsed["cookies"])}


_PROXY_AUTH_RE = re.compile(
    r"^([a-zA-Z][a-zA-Z0-9+.\-]*://)([^:@/]*):([^@/]*)@(.*)$")


def mask_proxy(url: str) -> str:
    """代理 URL 脱敏 —— 只抹 `user:password@` 里的 **password**，host:port 原样保留
    （前端要显示它、用户要认得出是哪个代理）。已是脱敏值时幂等。

    ⚠️ 与它**成对**的是 `update_config` 里的 `merge_sensitive` 回填 —— 少了那一半，
    用户「打开设置页 → 不改 → 保存」就会把 `***` 写进配置，真实密码无声丢失。
    """
    if not url or "@" not in url:
        return url
    m = _PROXY_AUTH_RE.match(url)
    if not m:
        return url
    scheme, user, _password, rest = m.groups()
    return f"{scheme}{user}:***@{rest}"


def _bypass_rules(cfg: dict) -> list[str]:
    """读取直连域名规则 —— **`None`（老配置缺键）与 `[]`（用户清空）必须区分**。

    ⚠️ 曾写成 `cfg.get(...) or DEFAULT_BYPASS_SUFFIXES`：用户清空规则 → 存 `[]` →
    下次打开设置页又看见一整排默认域名 → 再点保存就静默变回「默认豁免」，
    而界面上没有任何异常。判据与 `net.configure_proxy` 的 `bypass is None` 同源；
    非 list/tuple 的脏值按「缺键」处理（回落到默认表，与启动时一致）。
    """
    rules = (cfg.get("fetch") or {}).get("proxy_bypass")
    if not isinstance(rules, (list, tuple)):
        return list(DEFAULT_BYPASS_SUFFIXES)
    return [str(x) for x in rules]


@router.get("/config")
async def get_config(request: Request, cfg=Depends(get_config_dep), cfg_lock=Depends(get_config_lock)):
    llm_key = cfg.get("llm", {}).get("api_key", "")
    return {
        "llm": {
            "provider": cfg.get("llm", {}).get("provider"),
            "api_key": mask_sensitive(llm_key) if llm_key else "",
            "model": cfg.get("llm", {}).get("model", {}).get(
                cfg.get("llm", {}).get("provider", "deepseek"), ""
            ),
        },
        # 优先读 scene_models（新格式），回退 llm_per_scene（旧格式）
        "llm_per_scene": cfg.get("scene_models") or cfg.get("llm_per_scene", {}),
        # ⚠️ 曾整块原样返回（含明文 dashscope / alibaba key）。前端零使用该段 → 逐字段脱敏。
        "cloud": _mask_fields(cfg.get("cloud", {}), ("dashscope", "alibaba")),
        "fetch": {
            "proxy": mask_proxy(cfg.get("fetch", {}).get("proxy", "")),
            # 直连域名不敏感（就是几张域名），原样返回 —— 前端要按行编辑它。
            # ⚠️ `[]` 不等于「没配过」，判据见 `_bypass_rules`。
            "proxy_bypass": _bypass_rules(cfg),
        },
        "auth": {
            "bilibili": mask_sensitive(cfg.get("auth", {}).get("bilibili", "")),
            "youtube": mask_sensitive(cfg.get("auth", {}).get("youtube", "")),
            "douyin": mask_sensitive(cfg.get("auth", {}).get("douyin", "")),
            # ⚠️ 曾原样返回 `<platform>_parsed` —— 那里含明文 cookies dict + netscape 全文
            #    （netscape 是 yt-dlp 可直接用的 cookie 文件内容，最敏感的形态）。
            #    改为只答「认出来没有、几个字段」，值一律不出门。
            "bilibili_parsed": _summarize_parsed("bilibili", cfg),
            "youtube_parsed": _summarize_parsed("youtube", cfg),
            "douyin_parsed": _summarize_parsed("douyin", cfg),
        },
        "data_dir": cfg.get("data_dir"),
        "agent_tools": _mask_agent_tools(cfg.get("agent_tools", {})),
        "target_language": cfg.get("target_language", "zh-CN"),
        "asr_silence_precheck": bool(cfg.get("asr_silence_precheck")),
    }


class ConfigUpdate(BaseModel):
    """配置更新请求——锁顶层字段，子字段保持灵活"""
    llm: dict[str, Any] | None = None
    cloud: dict[str, Any] | None = None
    fetch: dict[str, Any] | None = None
    auth: dict[str, Any] | None = None
    log_level: str | None = None
    data_dir: str | None = None
    agent_tools: dict[str, Any] | None = None
    target_language: str | None = None
    asr_silence_precheck: bool | None = None

    model_config = {"extra": "forbid"}  # 拒绝未预期的顶层 key


@router.post("/config")
async def update_config(data: ConfigUpdate, request: Request, cfg=Depends(get_config_dep), cfg_lock=Depends(get_config_lock)):
    """保存配置，自动解析 Cookie"""
    with cfg_lock:

        # LLM 配置
        if data.llm:
            llm_data = data.llm
            # 脱敏保护：前端发回 *** 时保留旧 key
            if llm_data.get("api_key"):
                old_key = cfg.get("llm", {}).get("api_key", "")
                llm_data["api_key"] = merge_sensitive(llm_data["api_key"], old_key)
            # 如果前端发来的 model 是字符串，存到对应 provider 下
            if isinstance(llm_data.get("model"), str) and llm_data.get("model"):
                provider = llm_data.get("provider") or cfg.get("llm", {}).get("provider", "deepseek")
                existing_models = cfg.get("llm", {}).get("model", {})
                existing_models[provider] = llm_data["model"]
                llm_data["model"] = existing_models
            elif not llm_data.get("model"):
                llm_data.pop("model", None)
            cfg["llm"] = {**cfg.get("llm", {}), **llm_data}

        # Cloud 配置 —— ⚠️ 与 GET 侧 `_mask_fields(cfg["cloud"], ("dashscope", "alibaba"))`
        # **成对**：GET mask 了几个字段，这里就必须回填几个。此前只回填 dashscope，而
        # alibaba 一并被 mask —— 用户「打开设置页 → 不改 → 保存」就把 `***` 写进
        # cloud.alibaba，真实 key 无声丢失（模式 #52：成对操作漏一半 = 完全没做）。
        if data.cloud:
            cloud_data = data.cloud
            for _f in ("dashscope", "alibaba"):
                if cloud_data.get(_f):
                    old_key = cfg.get("cloud", {}).get(_f, "")
                    cloud_data[_f] = merge_sensitive(cloud_data[_f], old_key)
            cfg["cloud"] = {**cfg.get("cloud", {}), **cloud_data}

        # Fetch 配置 —— ⚠️ 与 GET 的 `mask_proxy` **成对**：少了这一半，用户「打开设置页 →
        # 不改 → 保存」就会把脱敏后的 `user:***@host` 写进配置，真实代理密码无声丢失
        # （前端 SettingsPage 确实把 GET 回来的 proxy 直接塞进输入框再原样提交）。
        if data.fetch:
            fetch_data = dict(data.fetch)
            if fetch_data.get("proxy"):
                old_proxy = cfg.get("fetch", {}).get("proxy", "")
                fetch_data["proxy"] = merge_sensitive(fetch_data["proxy"], old_proxy)
            cfg["fetch"] = {**cfg.get("fetch", {}), **fetch_data}
            # 改完立刻生效：模块级规则（proxy_for / yt-dlp）无条件更新，环境变量那半
            # 在 proxy 非空时才写（apply_proxy_env 空值直接 return，不清既有变量）。
            # ⚠️ 必须用**回填后**的 cfg，不能用 fetch_data —— 后者可能仍是 `***`。
            configure_proxy(cfg["fetch"].get("proxy", ""),
                            cfg["fetch"].get("proxy_bypass"))

        # Auth — Cookie（脱敏保护）
        #
        # ⚠️ 此前这里还把每个平台**再多写两份派生副本**（`<platform>_parsed.cookies` +
        #    `.netscape`）—— 同一份 cookie 在配置里存成**三份**，而 `netscape` 就是
        #    yt-dlp 可直接使用的 cookie 文件内容（最敏感的形态）。
        #    但 `auto_parse()` 是**纯确定性函数**：派生数据不该落盘、不该有第二个真相源
        #    （两份副本会在用户改 cookie 时与 `auth.<platform>` 漂移）。
        #    全仓唯一的读者 `GET /api/config` 已改为**实时派生摘要**（`_summarize_parsed`），
        #    前端对 `_parsed` 零命中 ⇒ 安全删除。循环里的 `pop` 负责清掉**历史落盘**的副本
        #    （它们会经 `_deep_merge` 回到内存，不清就会一直被写回去）。
        if data.auth:
            auth = cfg.get("auth", {})
            for _platform in ("bilibili", "youtube", "douyin"):
                auth.pop(f"{_platform}_parsed", None)
                _raw = data.auth.get(_platform, "")
                if _raw and _raw.strip():
                    auth[_platform] = merge_sensitive(_raw, auth.get(_platform, ""))
            cfg["auth"] = auth

        # 目标语言
        if data.target_language is not None:
            cfg["target_language"] = data.target_language
        if data.asr_silence_precheck is not None:
            cfg["asr_silence_precheck"] = data.asr_silence_precheck

        # Agent 工具配置 — Tavily API Key 脱敏保护
        if data.agent_tools:
            # 深拷贝后再合并：`data.agent_tools` 是请求体本身，就地改它等于把
            # 掩码值写回请求对象，后续谁再读这个字段都会拿到脏值
            merged_at = copy.deepcopy({**cfg.get("agent_tools", {}), **data.agent_tools})
            # 与 GET 的 `_mask_agent_tools` 成对（字段清单同样来自 SECRET_SCALARS）
            merge_secret_branch(merged_at, cfg.get("agent_tools", {}), "agent_tools")
            cfg["agent_tools"] = merged_at

        # 日志级别 — 立即生效
        if data.log_level is not None:
            import logging
            level = getattr(logging, data.log_level.upper(), logging.INFO)
            logging.getLogger().setLevel(level)
            logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
            logger.info("日志级别已更新为 %s", data.log_level.upper())

        # 持久化到 config.yaml
        _save_config(cfg)

    return {"status": "ok"}


def _resolve_detect_base_url(cfg: dict, provider: str, explicit: str) -> str:
    """`/llm/models` 的 base_url 解析：显式传入 > 用户配置 > 内置厂商默认。

    ⚠️ 抽成**纯函数**是为了让它可被测试直调（P1-14）：这段逻辑连同那份手写的两家
    字典一起长在路由函数体里，测试无从下手——于是「第三档只认两家」的分叉存活了很久
    （`detect_models` 会发真实网络请求，直调端点的代价没人愿意付）。
    第三档走 `core/provider_defaults.default_base_url`（内置厂商表的唯一真相源）。
    """
    if explicit:
        return explicit
    from_cfg = (cfg.get("llm", {}) or {}).get("base_url", {}).get(provider, "")
    if from_cfg:
        return from_cfg
    return default_base_url(provider)


@router.post("/llm/models")
async def detect_models(data: dict, request: Request, cfg=Depends(get_config_dep)):
    """从厂商 API 动态检测可用模型列表"""
    provider = data.get("provider", "")
    api_key = data.get("api_key", "")
    base_url = data.get("base_url", "")

    if provider_requires_api_key(provider) and not api_key:
        raise AppError("DETECT_NO_API_KEY", "请先填写 API Key")

    # 构建 base_url（三档回退见 `_resolve_detect_base_url`）
    base_url = _resolve_detect_base_url(cfg, provider, base_url)

    if not base_url:
        raise AppError("DETECT_NO_BASE_URL", "无法确定 API 地址")

    # URL 安全校验：只允许 http/https，必须有有效 hostname
    from urllib.parse import urlparse
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https"):
        raise AppError("DETECT_BAD_SCHEME", "API 地址必须以 http:// 或 https:// 开头")
    if not parsed.hostname:
        raise AppError("DETECT_BAD_URL", "API 地址格式无效（缺少主机名）")
    if "@" in parsed.hostname:
        raise AppError("DETECT_BAD_URL", "API 地址格式无效")

    # 归一为可拼 /models 的根 —— 与 `routers/model.py` 的 test_connection / refresh_models
    # **共用同一个函数**（此前是本文件里的第三份逐字副本，判据「是否以 /v1 结尾」对
    # google（`.../v1beta/openai`）与 zhipu（`.../api/paas/v4`）都不成立）。
    # ⚠️ 本端点目前**前端零调用**（`api/settings.ts` 的 detectModels 定义了但无调用方），
    #    仍一并收敛——死代码若被复活，不该带着一份不一致的判据回来。
    url = api_root(base_url) + "/models"

    try:
        import requests as req
        # keyless 厂商不发 Authorization 头 —— 与 `routers/model.py::test_connection` 同一判据
        headers = {"Authorization": f"Bearer {api_key}"} if provider_requires_api_key(provider) else {}
        resp = req.get(url, headers=headers, timeout=15)
        if resp.status_code != 200:
            raise AppError("DETECT_REQUEST_FAILED", f"请求失败 ({resp.status_code}): {resp.text[:200]}")

        data = resp.json()
        items = data.get("data", [])

        # 过滤：只保留 chat/completion 相关模型，排除 embedding/moderation/audio 等
        chat_keywords = ["chat", "gpt", "claude", "deepseek", "v4", "r1", "v3", "sonnet", "opus", "haiku", "4o", "4-turbo", "4.1", "reasoner"]
        models = []
        for m in items:
            mid = m.get("id", "")
            # 跳过明显非 chat 的模型
            if any(skip in mid for skip in ["embedding", "moderation", "tts", "whisper", "dall-e", "babbage", "davinci", "omni"]):
                continue
            models.append({"id": mid, "name": mid, "desc": m.get("owned_by", "")})

        # 去重并排序
        seen = set()
        unique = []
        for m in models:
            if m["id"] not in seen:
                seen.add(m["id"])
                unique.append(m)

        logger.info(f"Detected {len(unique)} models from {provider}")
        return {"models": unique[:50]}  # 最多50个
    except Exception as e:
        raise AppError("DETECT_FAILED", f"检测失败: {str(e)[:200]}")
