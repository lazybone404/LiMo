"""DashScope 异步转写结果的 URL 提取 —— 两种形状都要认。

回归：只认 fun-asr 的 `results[].output.results[].transcription_url` 时，
paraformer-v2 的直接形状（`results[].transcription_url`）被漏掉，任务 SUCCEEDED
却返回 0 段，最终表现成「ASR 引擎失败」。
"""
from app.engines.asr_cloud import DashScopeASREngine

find = DashScopeASREngine._find_transcription_url


def test_direct_paraformer_shape():
    assert find({"results": [{"transcription_url": "https://x/a.json"}]}) == "https://x/a.json"


def test_nested_fun_asr_shape():
    out = {"results": [{"output": {"results": [{"transcription_url": "https://x/b.json"}]}}]}
    assert find(out) == "https://x/b.json"


def test_top_level_url():
    assert find({"transcription_url": "https://x/c.json"}) == "https://x/c.json"


def test_no_url():
    assert find({"results": [{"file_url": "https://x/audio.mp3"}]}) is None
    assert find({}) is None


fail = DashScopeASREngine._task_failure


def test_task_failure_no_speech():
    out = {"task_status": "FAILED", "results": [{
        "subtask_status": "FAILED",
        "code": "SUCCESS_WITH_NO_VALID_FRAGMENT",
        "message": "SUCCESS_WITH_NO_VALID_FRAGMENT",
    }]}
    assert fail(out) == ("no_speech", "")


def test_task_failure_other_reason_is_explicit():
    out = {"task_status": "FAILED", "results": [{
        "subtask_status": "FAILED",
        "code": "InvalidFile.DownloadFailed",
        "message": "download failed",
    }]}
    assert fail(out) == ("failed", "InvalidFile.DownloadFailed download failed")


def test_task_success():
    assert fail({"task_status": "SUCCEEDED",
                 "results": [{"subtask_status": "SUCCEEDED"}]}) is None
