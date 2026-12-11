import asyncio
import json
from datetime import date
from types import SimpleNamespace
import pytest

from app.core.pricing import usage_record
from app.core.transcript_meta import build_artifact_meta
from app.services.artifact_usage import summary
from app.storage.store import markdown_version_path
from app.llm import LLMService


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r\r\n"])
@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_summary_counts_versions_and_reads_only_headers(tmp_path, ending, bom):
    class Store:
        def list_transcripts(self):
            return [{"id": "doc"}]

        def get_doc_dir(self, _):
            return tmp_path

        def list_markdown_entries(self, _):
            return [{"mode": "notes", "version": i} for i in range(1, 5)]

    today = date.today().isoformat()
    for i, usage in enumerate([{"input": 100, "output": 10, "cost": .01, "cached": 0},
                               {"input": 40, "output": 4, "reasoning": 2}, None], 1):
        path = markdown_version_path(tmp_path, "notes", i)
        path.parent.mkdir(parents=True, exist_ok=True)
        generated = {"generatedAt": today + "T12:00:00", "model": "test"}
        if usage:
            generated["usage"] = usage
        head = build_artifact_meta("notes", generated=generated)
        # Invalid UTF-8 in the body catches accidental whole-file reads.
        path.write_bytes(bom + ('<!-- limo-meta ' + json.dumps(head) + ' -->' + ending).encode() + b'\xff')
    result = summary(Store(), 7)
    row = result["models"][0]
    assert row == {"provider": "", "model": "test", "input": 140, "output": 14,
                   "turns": 2, "cached": 0, "reasoning": 2, "cost": None}
    markdown_version_path(tmp_path, "notes", 1).unlink()
    assert summary(Store(), 7)["models"][0]["input"] == 40


def test_usage_details_keep_zero_and_missing_distinct():
    assert usage_record(10, 2, details={"cached_tokens": 0, "reasoning_tokens": 1}) == {
        "input": 10, "output": 2, "cached": 0, "reasoning": 1}
    assert "cached" not in usage_record(10, 2)


def test_stream_collects_optional_details():
    async def run():
        llm = LLMService({"llm": {"provider": "dashscope", "model": {"dashscope": "test"}}})

        async def create(**kwargs):
            async def chunks():
                yield SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=10,
                    completion_tokens=2, prompt_tokens_details={"cached_tokens": 0},
                    completion_tokens_details=SimpleNamespace(reasoning_tokens=1)))
            return chunks()

        llm._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        total = {}
        _ = [part async for part in llm.stream("test", on_usage=total.update)]
        assert total == {"prompt_tokens": 10, "completion_tokens": 2, "cached_tokens": 0,
                         "reasoning_tokens": 1}
    asyncio.run(run())
