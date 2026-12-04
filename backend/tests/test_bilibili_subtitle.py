"""B站字幕直拉：Cookie 缺失的显性提示、元信息不被 player 响应覆盖、WBI 签名失败可回退。"""
import logging

from app.adapters import bilibili_subtitle as bs


class _Resp:
    status_code = 200

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


VIEW = {"code": 0, "data": {"cid": 123, "title": "视频标题", "pic": "https://cover/1.jpg",
                            "owner": {"name": "UP 名"}}}
PLAYER = {"code": 0, "data": {"subtitle": {"subtitles": [
    {"lan": "ai-zh", "ai_type": 0, "subtitle_url": "//sub.example/zh.json"},
    {"lan": "ai-en", "ai_type": 1, "subtitle_url": "//sub.example/en.json"},
]}}}
SUBS = {"body": [
    {"from": 0.0, "to": 1.5, "content": "第一句"},
    {"from": 1.5, "to": 3.0, "content": "第二句"},
]}
NAV_FAIL = {"code": -101, "data": {}}


def _fake_get(url, params=None, headers=None, timeout=None):
    if url.endswith("/x/web-interface/nav"):
        return _Resp(NAV_FAIL)
    if url.endswith("/x/web-interface/view"):
        return _Resp(VIEW)
    if url.endswith("/x/player/wbi/v2"):
        return _Resp(PLAYER)
    if "sub.example" in url:
        return _Resp(SUBS)
    raise AssertionError(url)


def test_no_cookie_warns_about_configuration(monkeypatch, caplog):
    # 真实行为：匿名调 player 返回 code=0 但字幕轨为 0（2026-12 实测）
    empty_player = {"code": 0, "data": {"subtitle": {"subtitles": []}}}

    def anon_get(url, params=None, headers=None, timeout=None):
        if url.endswith("/x/web-interface/view"):
            return _Resp(VIEW)
        if url.endswith("/x/player/wbi/v2"):
            return _Resp(empty_player)
        if url.endswith("/x/web-interface/nav"):
            return _Resp(NAV_FAIL)
        raise AssertionError(url)

    monkeypatch.setattr(bs.requests, "get", anon_get)
    with caplog.at_level(logging.WARNING):
        assert bs.fetch_subtitles("https://www.bilibili.com/video/BV1xx", "") is None
    assert any("未配置 Cookie" in r.message for r in caplog.records)


def test_metadata_comes_from_view_not_player(monkeypatch):
    # 回归：view 与 player 两次响应曾共用变量 `data`，标题/封面从 player 里取成空。
    monkeypatch.setattr(bs.requests, "get", _fake_get)
    out = bs.fetch_subtitles("https://www.bilibili.com/video/BV1xx", "SESSDATA=abc")
    assert out is not None
    assert out["title"] == "视频标题"
    assert out["cover_url"] == "https://cover/1.jpg"
    assert out["uploader"] == "UP 名"
    assert out["language"] == "ai-zh"
    assert [s["text"] for s in out["segments"]] == ["第一句", "第二句"]


def test_wbi_sign_failure_falls_back_to_unsigned(monkeypatch):
    # nav 不可用 → 签名原样返回参数；player 仍应被调用并拿到字幕
    monkeypatch.setattr(bs.requests, "get", _fake_get)
    signed = bs._wbi_sign({"bvid": "BV1xx", "cid": 1}, {})
    assert "w_rid" not in signed
    assert bs.fetch_subtitles("https://www.bilibili.com/video/BV1xx", "SESSDATA=abc") is not None


VIEW_MULTI = {"code": 0, "data": {
    "cid": 100, "title": "多P视频", "pic": "https://cover/1.jpg",
    "owner": {"name": "UP"},
    "pages": [{"cid": 100}, {"cid": 200}],
}}


def test_multi_page_url_uses_its_own_cid(monkeypatch):
    seen = {}

    def fake(url, params=None, headers=None, timeout=None):
        if url.endswith("/x/web-interface/view"):
            return _Resp(VIEW_MULTI)
        if url.endswith("/x/player/wbi/v2"):
            seen["cid"] = params.get("cid")
            return _Resp(PLAYER)
        if url.endswith("/x/web-interface/nav"):
            return _Resp(NAV_FAIL)
        if "sub.example" in url:
            return _Resp(SUBS)
        raise AssertionError(url)

    monkeypatch.setattr(bs.requests, "get", fake)
    out = bs.fetch_subtitles("https://www.bilibili.com/video/BV1xx?p=2", "SESSDATA=abc")
    assert out is not None
    assert seen["cid"] == 200


def test_transient_failure_is_retried(monkeypatch):
    calls = {"view": 0}
    monkeypatch.setattr(bs.time, "sleep", lambda *_: None)

    def fake(url, params=None, headers=None, timeout=None):
        if url.endswith("/x/web-interface/view"):
            calls["view"] += 1
            if calls["view"] == 1:
                raise bs.requests.Timeout()
            return _Resp(VIEW)
        if url.endswith("/x/player/wbi/v2"):
            return _Resp(PLAYER)
        if url.endswith("/x/web-interface/nav"):
            return _Resp(NAV_FAIL)
        if "sub.example" in url:
            return _Resp(SUBS)
        raise AssertionError(url)

    monkeypatch.setattr(bs.requests, "get", fake)
    assert bs.fetch_subtitles("https://www.bilibili.com/video/BV1xx", "SESSDATA=abc") is not None
    assert calls["view"] == 2


def test_b23_short_link_gets_bilibili_cookie(monkeypatch):
    from app.routers.ingest import _inject_cookies
    from app.core.types import InputType, PipelineInput

    class Adapter:
        name = "video"
        cookies = ""

    a = Adapter()
    _inject_cookies(a, PipelineInput(type=InputType.URL, url="https://b23.tv/abc"),
                    {"auth": {"bilibili": "SESSDATA=abc"}})
    assert a.cookies == "SESSDATA=abc"


def test_devtools_table_is_converted_to_header():
    # 设置页提示用户复制的就是 DevTools 表格；此前 B 站分支直接当 header 用，
    # 下游判成「没有 SESSDATA」。
    from app.routers.ingest import _inject_cookies
    from app.core.types import InputType, PipelineInput

    class Adapter:
        name = "video"
        cookies = ""

    table = ("Name\tValue\tDomain\tPath\n"
             "SESSDATA\tabc%2C1\t.bilibili.com\t/\n"
             "bili_jct\txx\t.bilibili.com\t/")
    a = Adapter()
    _inject_cookies(a, PipelineInput(type=InputType.URL, url="https://www.bilibili.com/video/BV1xx"),
                    {"auth": {"bilibili": table}})
    assert "SESSDATA=abc%2C1" in a.cookies
    assert "bili_jct=xx" in a.cookies


def test_bare_sessdata_value_gets_key():
    from app.routers.ingest import _inject_cookies
    from app.core.types import InputType, PipelineInput

    class Adapter:
        name = "video"
        cookies = ""

    a = Adapter()
    _inject_cookies(a, PipelineInput(type=InputType.URL, url="https://www.bilibili.com/video/BV1xx"),
                    {"auth": {"bilibili": "abc%2C123"}})
    assert a.cookies == "SESSDATA=abc%2C123"


def test_ep_url_resolves_season_then_player(monkeypatch):
    def fake_get(url, *, headers, params=None, timeout=10, attempts=2):
        if url.endswith("/pgc/view/web/season"):
            assert params == {"ep_id": "299883"}
            return {"result": {"title": "番剧标题", "cover": "https://cover/ep.jpg",
                               "episodes": [{"id": 299883, "bvid": "BV1ep", "cid": 999,
                                             "cover": "https://cover/ep.jpg"}]}}
        if url.endswith("/x/player/wbi/v2"):
            assert params.get("bvid") == "BV1ep" and params.get("cid") == 999
            return {"code": 0, "data": {"subtitle": {"subtitles": [
                {"lan": "zh", "subtitle_url": "https://sub.example/zh.json"},
            ]}}}
        if "sub.example" in url:
            return SUBS
        raise AssertionError(url)

    monkeypatch.setattr(bs, "_get_json", fake_get)
    monkeypatch.setattr(bs, "_wbi_sign", lambda params, headers: params)
    out = bs.fetch_subtitles("https://www.bilibili.com/bangumi/play/ep299883", "SESSDATA=abc")
    assert out is not None
    assert out["title"] == "番剧标题"
    assert out["cover_url"] == "https://cover/ep.jpg"
    assert len(out["segments"]) == 2


def test_ss_url_uses_season_id_param(monkeypatch):
    def fake_get(url, *, headers, params=None, timeout=10, attempts=2):
        if url.endswith("/pgc/view/web/season"):
            assert params == {"season_id": "28747"}
            return {"result": {"title": "季标题", "cover": "https://cover/s.jpg",
                               "episodes": [{"id": 1, "bvid": "BV1ss", "cid": 77,
                                             "cover": "https://cover/s.jpg"}]}}
        if url.endswith("/x/player/wbi/v2"):
            return {"code": 0, "data": {"subtitle": {"subtitles": [
                {"lan": "zh", "subtitle_url": "https://sub.example/zh.json"}]}}}
        if "sub.example" in url:
            return SUBS
        raise AssertionError(url)

    monkeypatch.setattr(bs, "_get_json", fake_get)
    monkeypatch.setattr(bs, "_wbi_sign", lambda params, headers: params)
    out = bs.fetch_subtitles("https://www.bilibili.com/bangumi/play/ss28747", "SESSDATA=abc")
    assert out is not None
    assert out["title"] == "季标题"
    assert len(out["segments"]) == 2
