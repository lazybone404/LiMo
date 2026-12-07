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


def test_pending_url_survives_restart(tmp_path):
    s = Store(str(tmp_path))
    s._get_or_create_doc_dir("tr_first", "第一篇", URL)
    s2 = Store(str(tmp_path))
    assert s2.find_by_url(URL)["id"] == "tr_first"
