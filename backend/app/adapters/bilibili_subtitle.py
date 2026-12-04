"""
B站字幕直拉 — 通过 B站官方 API 获取字幕，无需下载视频。
参照 BiliNote pipe_subtitle 和 bilibili_downloader.py。
优先策略：人工中文 > AI中文 > 任意语言
"""

import hashlib
import json
import logging
import re
import time
import urllib.parse
from typing import Optional

import requests

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

#: WBI 签名的 64 位置换表（B站前端公开常量）。
MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]


def _wbi_sign(params: dict, headers: dict) -> dict:
    """`/x/player/wbi/v2` 的 WBI 签名。

    2026-12 实测不签名也能返回字幕，但 B 站对需要登录的接口随时可能收紧；
    签名失败时**退回原参数**（不把「签不了」升级成「没有字幕」）。
    """
    try:
        nav = requests.get("https://api.bilibili.com/x/web-interface/nav",
                           headers=headers, timeout=10).json()
        img = (nav.get("data") or {}).get("wbi_img") or {}
        img_url, sub_url = img.get("img_url", ""), img.get("sub_url", "")
        if not img_url or not sub_url:
            return params
        img_key = img_url.rsplit("/", 1)[-1].split(".")[0]
        sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0]
        mixin = "".join((img_key + sub_key)[i] for i in MIXIN_TAB)[:32]
        p = dict(params)
        p["wts"] = int(time.time())
        items = sorted((k, v) for k, v in p.items() if v not in ("", None))
        query = "&".join(
            f"{urllib.parse.quote(str(k), safe='')}={urllib.parse.quote(str(v), safe='')}"
            for k, v in items
        )
        p["w_rid"] = hashlib.md5((query + mixin).encode()).hexdigest()
        return p
    except Exception:  # noqa: BLE001 —— 签名是加固项，不是字幕的前置条件
        return params


def _extract_target(url: str) -> Optional[tuple[str, str, int]]:
    """从 B站 URL 提取 `(kind, id, 分 P)`。

    kind：
      - `bv`：id 是 BV 号（`/video/BV…`）；
      - `av`：id 是纯数字 aid（`/video/av…`，老链接）；
      - `ep`：id 是 ep_id（`/bangumi/play/ep…`）；
      - `ss`：id 是 season_id（`/bangumi/play/ss…`）。
    支持 b23.tv 短链与 `?p=N`。

    ⚠️ 多 P 视频的每个 P 有独立 cid 与字幕；只取顶层 cid 会让 `?p=2` 永远拿到
    第一 P 的字幕（看起来「字幕内容和视频对不上」）。
    """
    if "b23.tv" in url.lower():
        try:
            resp = requests.head(url, allow_redirects=True, timeout=10,
                                headers={"User-Agent": USER_AGENT})
            url = resp.url
        except requests.RequestException:
            return None

    pm = re.search(r"[?&]p=(\d+)", url)
    page = max(1, int(pm.group(1))) if pm else 1

    m = re.search(r"/bangumi/play/(ep|ss)(\d+)", url)
    if m:
        return m.group(1), m.group(2), page
    m = re.search(r"/video/(BV[0-9A-Za-z]+|av\d+)", url, re.IGNORECASE)
    if m:
        token = m.group(1)
        if token.lower().startswith("av"):
            return "av", token[2:], page
        return "bv", token, page
    m = re.search(r"BV([0-9A-Za-z]+)", url)
    if m:
        return "bv", f"BV{m.group(1)}", page
    return None


class _Retryable(Exception):
    """可重试的瞬时失败（超时 / 412 / -352）。"""


def _get_json(url: str, *, headers: dict, params: dict | None = None,
              timeout: int = 10, attempts: int = 2) -> dict:
    """GET → JSON，对**瞬时**失败重试一次；业务错误码不重试。

    B站字幕接口的失败大多是网络抖动或 412 风控，而调用方的兜底是「下载音频 +
    语音识别」（几十秒、可能计费）。一次 0.8 秒的重试比一次白跑划算。
    """
    last: Exception | None = None
    for i in range(attempts):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
            if resp.status_code == 412:
                raise _Retryable("HTTP 412")
            data = resp.json()
            if data.get("code") in (-352, -412):
                raise _Retryable(f"code={data.get('code')}")
            return data
        except (requests.Timeout, requests.ConnectionError, _Retryable, ValueError) as e:
            last = e
            if i == attempts - 1:
                break
            time.sleep(0.8 * (i + 1))
    raise last if last else RuntimeError("请求失败")


def fetch_subtitles(video_url: str, cookie: str = "") -> Optional[dict]:
    """
    B站 API 直拉字幕。返回 {"segments": [...], "language": "zh", "full_text": "..."}
    或 None（无可用字幕）。
    """
    target = _extract_target(video_url)
    if not target:
        logger.info("无法识别 B站 视频标识: %s", video_url[:60])
        return None
    kind, ident, page = target

    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://www.bilibili.com",
    }
    if cookie:
        # 剥掉可能包裹的引号（yaml 可能序列化时加了引号）
        cookie = cookie.strip().strip("'\"").strip()
        if cookie:
            # HTTP header 值必须是 latin-1 编码，过滤非法字符
            headers["Cookie"] = cookie.encode("latin-1", errors="replace").decode("latin-1")

    # 1. 解析 bvid / cid / 元信息
    bvid = ident
    try:
        if kind in ("ep", "ss"):
            # 番剧走 PGC 接口（注意：**没有 `/x/` 前缀**，加到 x/ 下会 404）
            # ⚠️ 参数名不能按 kind 拼：`ss` 对应的是 `season_id`，不是 `ss_id`
            season = _get_json(
                "https://api.bilibili.com/pgc/view/web/season",
                params={"season_id" if kind == "ss" else "ep_id": ident},
                headers=headers, timeout=10,
            )
            result = season.get("result") or {}
            episodes = result.get("episodes") or []
            ep = next((e for e in episodes if str(e.get("id")) == ident), None)
            ep = ep or (episodes[0] if episodes else None)
            if not ep or not ep.get("bvid") or not ep.get("cid"):
                logger.info("番剧未取到分集信息: %s %s", kind, ident)
                return None
            bvid = ep["bvid"]
            cid = ep["cid"]
            view_data = {"data": {
                "title": result.get("title") or ep.get("share_copy") or "",
                "pic": ep.get("cover") or result.get("cover") or "",
                "owner": {},
            }}
        else:
            params = {"aid": ident} if kind == "av" else {"bvid": ident}
            view_data = _get_json(
                "https://api.bilibili.com/x/web-interface/view",
                params=params, headers=headers, timeout=10,
            )
            if view_data.get("code") != 0:
                logger.info("view API 错误: %s=%s code=%d msg=%s",
                           kind, ident, view_data.get("code"), view_data.get("message"))
                return None
            bvid = view_data["data"].get("bvid") or bvid
            pages = view_data["data"].get("pages") or []
            if page > 1 and len(pages) >= page:
                cid = pages[page - 1].get("cid")
            else:
                cid = view_data["data"].get("cid")
            if not cid:
                logger.info("未获取到 cid: %s", bvid)
                return None
    except requests.Timeout:
        logger.warning("B站 视频信息超时: %s", ident)
        return None
    except requests.RequestException as e:
        logger.warning("B站 视频信息请求失败: %s", e)
        return None

    # 2. player API → 字幕列表（带 WBI 签名；签名失败自动退回不签名）
    try:
        player_url = "https://api.bilibili.com/x/player/wbi/v2"
        player_data = None
        for attempt in range(2):
            try:
                player_data = _get_json(
                    player_url,
                    params=_wbi_sign({"bvid": bvid, "cid": cid}, headers),
                    headers=headers, timeout=10, attempts=1,
                )
                break
            except Exception:
                if attempt == 1:
                    raise
                time.sleep(0.8)
        if player_data.get("code") != 0:
            logger.info("player API 错误: bvid=%s code=%d", bvid, player_data.get("code"))
            return None
        subtitles = player_data.get("data", {}).get("subtitle", {}).get("subtitles", [])
    except requests.Timeout:
        logger.warning("player API 超时: %s", bvid)
        return None
    except requests.RequestException as e:
        logger.warning("player API 请求失败: %s", e)
        return None

    if not subtitles:
        # ⚠️ 匿名接口现在**恒返回空字幕**（2026-12 实测），与「这个视频真没字幕」
        # 无法区分。不把 Cookie 缺失单独点名，用户只会看到「字幕功能坏了」，
        # 而程序其实会回退到下载 + 语音识别（慢且可能计费）。
        if "SESSDATA=" not in (cookie or ""):
            logger.warning(
                "B站字幕为空：未配置 Cookie（设置 → 导入 → B站 Cookie），"
                "将回退下载 + 语音识别"
            )
        else:
            logger.info("%s 无可用字幕轨", bvid)
        return None

    # 3. 优先级选轨：人工中文 > AI中文 > 任意
    def _is_zh(s):
        lan = (s.get("lan") or "").lower()
        return lan.startswith("zh") or lan == "ai-zh"

    # 人工字幕没有 `ai_type` 字段；`ai_type=0` 的 ai-zh 是 AI 中文，
    # 不能当人工轨优先。只有都拿不到时才退到任意一条。
    chosen = next((s for s in subtitles if _is_zh(s) and "ai_type" not in s), None)
    if not chosen:
        chosen = next((s for s in subtitles if _is_zh(s)), None)
    if not chosen:
        chosen = subtitles[0]

    sub_url = chosen.get("subtitle_url")
    if not sub_url:
        logger.info("%s 字幕轨无 subtitle_url（可能需 Cookie）", bvid)
        return None
    if sub_url.startswith("//"):
        sub_url = "https:" + sub_url

    # 4. 下载解析字幕 JSON
    try:
        body = _get_json(sub_url, headers=headers, timeout=15).get("body", [])
    except requests.Timeout:
        logger.warning("字幕JSON下载超时: %s", bvid)
        return None
    except requests.RequestException as e:
        logger.warning("字幕JSON下载失败: %s", e)
        return None

    segments = []
    for item in body:
        text = (item.get("content") or "").strip()
        if text:
            segments.append({
                "start": float(item.get("from", 0)),
                "end": float(item.get("to", 0)),
                "text": text,
            })

    if not segments:
        logger.info("%s 字幕内容为空", bvid)
        return None

    full_text = " ".join(s["text"] for s in segments)
    lan = chosen.get("lan") or "zh"

    # 提取视频元信息（标题、封面）— view API 返回的 data.data
    video_info = view_data.get("data", {})
    title = video_info.get("title", "")
    pic = video_info.get("pic", "")
    uploader = video_info.get("owner", {}).get("name", "")

    logger.info("✅ B站字幕直拉: %s lan=%s %d段 title=%s", bvid, lan, len(segments), title[:40] if title else "")
    return {
        "language": lan, "full_text": full_text,
        "segments": segments, "source": "bilibili_api",
        "title": title, "cover_url": pic, "uploader": uploader,
    }
