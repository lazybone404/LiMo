"""
Cookie 解析 — 用户粘贴原始字符串，系统自动提取关键字段。
不让用户手动找出 SESSDATA/bili_jct。
"""

import json
import re
from typing import Optional


# 各平台需要的关键 cookie 字段
PLATFORM_KEYS = {
    "bilibili": ["SESSDATA", "bili_jct", "buvid3", "DedeUserID", "buvid4"],
    "youtube": ["SAPISID", "HSID", "SSID", "APISID", "SID", "LOGIN_INFO", "PREF"],
    # 抖音没有标准化的关键字段名，保留全部 cookie
}

REQUIRED_KEYS = {
    "bilibili": ["SESSDATA", "bili_jct"],
    "youtube": ["SAPISID"],
}


def _clean(value: str) -> str:
    return value.strip().strip("'\"").strip()


def _add(cookies: dict[str, str], key: str, value: str) -> None:
    key, value = _clean(key), _clean(value)
    # 空值 cookie（如某些开关位）对登录没有意义；保留会让 header 变长且难读
    if key and value:
        cookies[key] = value


def _from_json(raw: str) -> dict[str, str]:
    """Cookie-Editor / EditThisCookie 的导出：数组或 `{"cookies": [...]}`。"""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    items = data if isinstance(data, list) else (
        data.get("cookies") if isinstance(data, dict) else None)
    out: dict[str, str] = {}
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and isinstance(it.get("name"), str) and "value" in it:
                _add(out, it["name"], str(it["value"]))
    return out


def _parse_standard(text: str, out: dict[str, str]) -> None:
    """`k=v; k=v`，也接受一行一个 `k=v`。"""
    for chunk in text.split(";"):
        chunk = chunk.strip()
        # `Set-Cookie: name=value` 已在调用方剥掉前缀；这里兜底
        if not chunk or "=" not in chunk:
            continue
        key, _, value = chunk.partition("=")
        _add(out, key, value)


def _from_header(raw: str) -> dict[str, str]:
    """`Cookie: ...` / cURL 的 `-H 'cookie: ...'` / `Set-Cookie: ...`。"""
    m = re.search(r"(?i)(?:^|[\s'\"])(cookie|set-cookie)\s*:\s*", raw)
    if not m:
        return {}
    rest = raw[m.end():]
    # cURL 与请求头都在引号/换行处结束；值里不会有这两个字符
    rest = re.split(r"[\n\'\"]", rest, 1)[0]
    if m.group(1).lower() == "set-cookie":
        # Set-Cookie 后面跟的是属性（Path/HttpOnly…），只要第一段 name=value
        rest = rest.split(";", 1)[0]
    out: dict[str, str] = {}
    _parse_standard(rest, out)
    return out


def parse_cookie_string(raw: str) -> dict[str, str]:
    """把用户粘贴的任意格式解析成 `{name: value}`。

    支持的粘贴情形（均有用例钉住）：
      1. 标准请求头：`SESSDATA=…; bili_jct=…`
      2. 带 `Cookie:` 前缀（从 Network 请求头复制）或 cURL 的 `-H 'cookie: …'`
      3. 浏览器 DevTools 表格（tab 分隔：Name / Value / Domain / …，可含表头行）
      4. Netscape cookie 文件（7 列，含 `# Netscape` 注释）
      5. Cookie-Editor / EditThisCookie 的 JSON 导出（数组或 `{"cookies": [...]}`）
      6. `Set-Cookie:` 响应头（只取第一段 name=value，忽略 Path/HttpOnly 等属性）
      7. 一行一个 `k=v`
      8. 只粘 `SESSDATA` 的**值**（没有任何键名）—— 这里返回 {}，由调用方补键名
    """
    if not raw:
        return {}
    raw = raw.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").strip()
    if not raw:
        return {}

    if raw[:1] in "[{":
        parsed = _from_json(raw)
        if parsed:
            return parsed

    header = _from_header(raw)
    if header:
        return header

    cookies: dict[str, str] = {}
    for line in raw.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            # `#HttpOnly_` 开头的 Netscape 行是有效 cookie，不跳过
            if line.lower().startswith("#httponly_"):
                line = line[len("#HttpOnly_"):]
            else:
                continue

        if "\t" in line:
            parts = [p.strip() for p in line.split("\t")]
            # Netscape：domain flag path secure expiry name value
            if (len(parts) >= 7 and parts[1].upper() in ("TRUE", "FALSE")
                    and parts[3].upper() in ("TRUE", "FALSE")
                    and parts[4].isdigit() and parts[5]):
                _add(cookies, parts[5], parts[6])
                continue
            # DevTools 表格：Name / Value / Domain / …
            if len(parts) >= 2:
                if parts[0].lower() in ("name", "名称") or parts[1].lower() in ("value", "值"):
                    continue
                _add(cookies, parts[0], parts[1])
                continue

        _parse_standard(line, cookies)

    return cookies

def extract_platform_cookie(raw: str, platform: str) -> dict[str, str]:
    """解析原始 cookie 并提取平台需要的字段"""
    cookies = parse_cookie_string(raw)
    keys = PLATFORM_KEYS.get(platform, [])

    if not keys:
        # 未定义关键字段的平台，保留所有解析出的 cookie
        return cookies

    return {k: v for k, v in cookies.items() if k in keys}


def to_netscape(cookies: dict[str, str], domain: str = ".bilibili.com") -> str:
    """将 cookie dict 转为 Netscape 格式（yt-dlp 需要）"""
    lines = ["# Netscape HTTP Cookie File"]
    for name, value in cookies.items():
        # domain flag path secure expires name value
        lines.append(f"{domain}\tTRUE\t/\tTRUE\t0\t{name}\t{value}")
    return "\n".join(lines) + "\n"


def auto_parse(raw: str) -> dict:
    """
    用户粘贴任意格式 → 自动识别平台 + 提取关键字段

    Returns:
        {"platform": "bilibili", "cookies": {...}, "netscape": "..."}
    """
    if not raw or not raw.strip():
        return {"platform": None, "cookies": {}, "netscape": ""}

    cookies = parse_cookie_string(raw)

    # 自动检测平台
    platform = None
    if "bili_jct" in cookies or "SESSDATA" in cookies or "buvid3" in cookies:
        platform = "bilibili"
    elif "SAPISID" in cookies or "LOGIN_INFO" in cookies:
        platform = "youtube"
    elif "s_v_web_id" in cookies or "fpk1" in cookies:
        platform = "douyin"

    if platform:
        if platform == "douyin":
            # 抖音保留全部 cookie（无标准化关键字段）
            netscape = to_netscape(cookies, ".douyin.com")
            return {
                "platform": platform,
                "cookies": dict(cookies),
                "netscape": netscape,
            }
        extracted = extract_platform_cookie(raw, platform)
        domain = ".bilibili.com" if platform == "bilibili" else ".youtube.com"
        netscape = to_netscape(extracted, domain)
        return {
            "platform": platform,
            "cookies": extracted,
            "netscape": netscape,
        }

    # 无法识别平台，保留原始
    return {"platform": None, "cookies": cookies, "netscape": raw}
