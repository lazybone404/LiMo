"""视频 URL 标识解析：B站 BV / av / 番剧 ep·ss，YouTube 普通 / Shorts / live。"""
from app.adapters.bilibili_subtitle import _extract_target
from app.adapters.youtube_subtitle import _extract_video_id


def test_bilibili_bv_and_page():
    assert _extract_target("https://www.bilibili.com/video/BV1abc?p=3") == ("bv", "BV1abc", 3)
    assert _extract_target("https://m.bilibili.com/video/BV1abc") == ("bv", "BV1abc", 1)


def test_bilibili_av_legacy():
    assert _extract_target("https://www.bilibili.com/video/av170001") == ("av", "170001", 1)


def test_bilibili_bangumi_ep_and_ss():
    assert _extract_target("https://www.bilibili.com/bangumi/play/ep299883") == ("ep", "299883", 1)
    assert _extract_target("https://www.bilibili.com/bangumi/play/ss28747") == ("ss", "28747", 1)


def test_bilibili_unrecognized():
    assert _extract_target("https://www.bilibili.com/read/cv123") is None


def test_youtube_variants():
    assert _extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=1") == "dQw4w9WgXcQ"
    assert _extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _extract_video_id("https://www.youtube.com/live/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert _extract_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
