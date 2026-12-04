"""yt-dlp 字幕兜底：选轨优先级与 VTT / SRT / json3 解析。

不发网络请求；只钉纯函数。真实兜底路径由「B站专用接口失败 → yt-dlp」的
手工验收覆盖（番剧 ep / 被 PO Token 拦的油管）。
"""
from app.adapters import ytdlp_subtitle as yt
from app.adapters.ytdlp_subtitle import _parse_json3, _parse_timed_text, _pick_track


def test_manual_pool_before_auto_pool():
    info = {
        "subtitles": {"en": [{"ext": "vtt", "url": "https://x/en.vtt"}]},
        "automatic_captions": {"zh-Hans": [{"ext": "vtt", "url": "https://x/zh.vtt"}]},
    }
    # 与 YouTube 专用路径同一条既有语义：人工轨优先于自动轨（哪怕语言不是中文）
    assert _pick_track(info) == ("en", "vtt", "https://x/en.vtt")


def test_auto_pool_when_no_manual():
    info = {"automatic_captions": {"zh-Hans": [{"ext": "vtt", "url": "https://x/zh.vtt"}]}}
    assert _pick_track(info) == ("zh-Hans", "vtt", "https://x/zh.vtt")


def test_pick_prefers_vtt_format():
    info = {"subtitles": {"zh": [
        {"ext": "ttml", "url": "https://x/a.ttml"},
        {"ext": "vtt", "url": "https://x/a.vtt"},
    ]}}
    assert _pick_track(info) == ("zh", "vtt", "https://x/a.vtt")


def test_parse_vtt_and_srt():
    vtt = """WEBVTT

00:00:01.000 --> 00:00:02.500
<v 说话人>第一句</v>

00:00:02.500 --> 00:00:04.000
第二句
"""
    assert _parse_timed_text(vtt) == [
        {"start": 1.0, "end": 2.5, "text": "第一句"},
        {"start": 2.5, "end": 4.0, "text": "第二句"},
    ]
    srt = """1
00:00:01,000 --> 00:00:02,000
Hello
"""
    assert _parse_timed_text(srt)[0]["text"] == "Hello"


def test_parse_json3():
    data = {"events": [
        {"tStartMs": 1000, "dDurationMs": 1500, "segs": [{"utf8": "你好"}]},
        {"tStartMs": 2500, "segs": [{"utf8": "世界"}]},
    ]}
    out = _parse_json3(data)
    assert out[0] == {"start": 1.0, "end": 2.5, "text": "你好"}
    assert out[1]["text"] == "世界"


def test_manual_pool_any_language_beats_auto_pool():
    info = {
        "subtitles": {"de": [{"ext": "vtt", "url": "https://x/de.vtt"}]},
        "automatic_captions": {"en": [{"ext": "vtt", "url": "https://x/en.vtt"}]},
    }
    assert _pick_track(info) == ("de", "vtt", "https://x/de.vtt")


def test_numeric_content_is_kept():
    srt = """1
00:00:01,000 --> 00:00:02,000
2024
"""
    assert _parse_timed_text(srt)[0]["text"] == "2024"


def test_fetch_decodes_utf8_vtt(monkeypatch):
    # resp.text 在 text/vtt 无 charset 时是 latin-1；必须用 content 解 UTF-8
    vtt = """WEBVTT

00:00:01.000 --> 00:00:02.000
你好世界
"""

    class FakeResp:
        content = vtt.encode("utf-8")
        def raise_for_status(self): pass

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download=False):
            return {"title": "t", "thumbnail": "", "uploader": "",
                    "subtitles": {"zh": [{"ext": "vtt", "url": "https://x/zh.vtt"}]}}

    import types
    fake_mod = types.SimpleNamespace(YoutubeDL=FakeYDL)
    monkeypatch.setitem(__import__("sys").modules, "yt_dlp", fake_mod)
    monkeypatch.setattr(yt.requests, "get", lambda *a, **k: FakeResp())
    out = yt.fetch_subtitles("https://www.youtube.com/watch?v=abcdefghijk", {})
    assert out is not None
    assert out["segments"][0]["text"] == "你好世界"
