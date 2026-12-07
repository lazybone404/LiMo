"""并发导入的 URL 占位去重（Store 层）。

判据：
1. 第一次 `_get_or_create_doc_dir(..., source_url)` 建占位条目并带 `sourceUrl`；
2. 同 URL 的第二个 tx 在锁内检查时抛 `DuplicateSourceURL`，且**不建目录**；
3. 占位写进 index 后，重建 Store（模拟重启）仍能 `find_by_url` 命中。
"""
import pytest

from app.storage.store import DuplicateSourceURL, Store

URL = "https://example.com/video/1"


def test_pending_placeholder_blocks_same_url(tmp_path):
    s = Store(str(tmp_path))
    d1 = s._get_or_create_doc_dir("tr_first", "第一篇", URL)
    assert d1.is_dir()
    assert s.find_by_url(URL)["id"] == "tr_first"

    with pytest.raises(DuplicateSourceURL) as ei:
        s._get_or_create_doc_dir("tr_second", "第二篇", URL)
    assert ei.value.entry["id"] == "tr_first"
    assert s.get_doc_dir("tr_second") is None, "重复请求不该留下空目录/占位"


def test_discard_pending_allows_retry(tmp_path):
    """失败后必须撤掉占位，否则重试会被自己的占位判成 duplicate_url。"""
    s = Store(str(tmp_path))
    d = s._get_or_create_doc_dir("tr_fail", "失败的导入", URL)
    assert d.is_dir()
    s.discard_pending_doc("tr_fail")
    assert s.find_by_url(URL) is None
    assert not d.exists()
    # 重试可以重新建
    assert s._get_or_create_doc_dir("tr_retry", "重试", URL).is_dir()


def test_discard_never_removes_saved_doc(tmp_path):
    from app.core.types import RawTranscript, SourceType

    s = Store(str(tmp_path))
    tx = RawTranscript(id="tr_saved", title="已保存", source_type=SourceType.TEXT,
                       engine="text", raw_text="正文", content_hash="h",
                       source_url=URL)
    assert s.save_transcript(tx)
    s.discard_pending_doc("tr_saved")
    assert s.find_by_url(URL)["id"] == "tr_saved", "ready=True 的文档不能被当成占位删"


def test_pending_url_survives_restart(tmp_path):
    s = Store(str(tmp_path))
    s._get_or_create_doc_dir("tr_first", "第一篇", URL)
    s2 = Store(str(tmp_path))
    assert s2.find_by_url(URL)["id"] == "tr_first"
