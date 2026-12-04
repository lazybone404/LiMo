"""Cookie 粘贴格式适配 —— 标准头 / Cookie 前缀 / cURL / DevTools 表格 / Netscape / JSON。

这些格式都来自同一个动作「从浏览器复制 Cookie」，只是复制位置不同；解析层必须都能认，
否则表现是「注入成功但下游判成没有 SESSDATA」，日志互相矛盾。
"""
from app.core.cookie_parser import auto_parse, parse_cookie_string


def test_standard_header():
    c = parse_cookie_string("SESSDATA=a%2C1; bili_jct=xx; buvid3=yy")
    assert c == {"SESSDATA": "a%2C1", "bili_jct": "xx", "buvid3": "yy"}


def test_cookie_prefix_and_curl():
    assert parse_cookie_string("Cookie: SESSDATA=abc; buvid3=def")["SESSDATA"] == "abc"
    raw = "curl 'https://x' -H 'cookie: SESSDATA=abc; buvid3=def' -H 'user-agent: x'"
    c = parse_cookie_string(raw)
    assert c["SESSDATA"] == "abc"
    assert c["buvid3"] == "def"


def test_devtools_table_with_header_row():
    raw = (
        "Name\tValue\tDomain\tPath\n"
        "SESSDATA\tabc\t.bilibili.com\t/\n"
        "bili_jct\txx\t.bilibili.com\t/\n"
        "foo\tbar\t.bilibili.com\t/"
    )
    c = parse_cookie_string(raw)
    assert c == {"SESSDATA": "abc", "bili_jct": "xx", "foo": "bar"}


def test_netscape_file_and_httponly_prefix():
    raw = (
        "# Netscape HTTP Cookie File\n"
        ".bilibili.com\tTRUE\t/\tFALSE\t1811832100\tSESSDATA\tabc\n"
        "#HttpOnly_.bilibili.com\tTRUE\t/\tFALSE\t1811832100\tbuvid3\tyy\n"
    )
    assert parse_cookie_string(raw) == {"SESSDATA": "abc", "buvid3": "yy"}


def test_json_exports():
    arr = '[{"name":"SESSDATA","value":"abc","domain":".bilibili.com"},{"name":"buvid3","value":"yy"}]'
    assert parse_cookie_string(arr) == {"SESSDATA": "abc", "buvid3": "yy"}
    wrapped = '{"cookies":[{"name":"SESSDATA","value":"abc"}]}'
    assert parse_cookie_string(wrapped) == {"SESSDATA": "abc"}


def test_set_cookie_response_header():
    raw = "Set-Cookie: SESSDATA=abc%2C1; Path=/; Domain=.bilibili.com; HttpOnly"
    assert parse_cookie_string(raw) == {"SESSDATA": "abc%2C1"}


def test_quoted_values_are_unwrapped():
    assert parse_cookie_string('SESSDATA="abc"; bili_jct=\'x\'') == {
        "SESSDATA": "abc", "bili_jct": "x",
    }


def test_single_value_is_not_parsed_here():
    # 只粘值没有键名：解析层返回空，由 _inject_cookies 补 SESSDATA=
    assert parse_cookie_string("abc%2C123") == {}


def test_auto_parse_detects_platform_and_extracts_keys():
    raw = "Name\tValue\tDomain\nSESSDATA\tabc\t.bilibili.com\nfoo\tbar\t.bilibili.com"
    info = auto_parse(raw)
    assert info["platform"] == "bilibili"
    # 只保留平台关键字段，避免把无关 cookie 塞进请求头
    assert info["cookies"] == {"SESSDATA": "abc"}
