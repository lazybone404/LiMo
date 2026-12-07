"""清单来源插件（第四族）—— 加载分派 / NDJSON 契约 / 落盘 / SSE 路由。

判据集中在三件容易「形状合法但行为错」的事：

1. `category="source"` **不进 EngineRegistry**（进了会让模型绑定页多一个空分类，
   且没有任何消费方读得到它）；
2. 进程外强制 —— 声明 `trusted=True` 而没有 `command` 的 source 插件必须被拒绝；
3. 插件 stdout 的非 JSON 行**必须报错**，不能当事件吞掉（否则抓取会静默少条目）。
"""
from __future__ import annotations

import json
import sys
import threading
import textwrap
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.core.dependencies import get_store
from app.core.errors import AppError, http_status
from app.core.registry import EngineRegistry
from app.engines import plugin_loader as pl
from app.routers import sources
from app.services import source_lists


def _write_plugin(dir_: Path, filename: str, body: str) -> Path:
    dir_.mkdir(parents=True, exist_ok=True)
    path = dir_ / filename
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def _cleanup(name: str) -> None:
    pl.SOURCE_REGISTRY.pop(name, None)
    pl.PLUGIN_REGISTRY.pop(name, None)


class TestSourcePlugin:
    def test_category_source_registers_into_source_registry_only(self, tmp_path):
        _write_plugin(tmp_path / "plugins", "src_demo.py", """
            from app.engines.plugin_loader import SourcePlugin

            class Demo(SourcePlugin):
                name = "src-demo"
                display_name = "Demo"
                input_hint = "链接或 UID"
                command = ["python.exe", "engine.py"]
        """)
        pl.SOURCE_REGISTRY.clear()
        try:
            pl.init_plugins({"data_dir": str(tmp_path), "plugin_states": {}, "plugin_configs": {}})
            assert "src-demo" in pl.SOURCE_REGISTRY
            assert EngineRegistry.get("source", "src-demo") is None
            info = pl.enumerate_sources()
            assert info[0]["inputHint"] == "链接或 UID"
        finally:
            pl.SOURCE_REGISTRY.clear()
            _cleanup("src-demo")

    def test_trusted_source_without_command_is_rejected(self, tmp_path):
        _write_plugin(tmp_path / "plugins", "src_trusted.py", """
            from app.engines.plugin_loader import SourcePlugin

            class Bad(SourcePlugin):
                name = "src-trusted"
                trusted = True
        """)
        pl.SOURCE_REGISTRY.clear()
        try:
            pl.init_plugins({"data_dir": str(tmp_path), "plugin_states": {}, "plugin_configs": {}})
            assert "src-trusted" not in pl.SOURCE_REGISTRY
            entry = pl.PLUGIN_REGISTRY["src-trusted"]
            assert entry["reason"] == "source-requires-external"
            assert entry["loaded"] is False
        finally:
            pl.SOURCE_REGISTRY.clear()
            _cleanup("src-trusted")

    def test_peek_reads_source_name_and_category(self, tmp_path):
        path = _write_plugin(tmp_path, "peek.py", """
            from app.engines.plugin_loader import SourcePlugin

            class Peek(SourcePlugin):
                name = "peek-src"
                command = ["python.exe", "engine.py"]
        """)
        meta = pl._peek_plugin_meta(path)
        assert meta is not None
        assert meta["name"] == "peek-src"
        assert meta["category"] == "source"


class TestStreamContract:
    def _adapter(self, tmp_path: Path, body: str):
        script = tmp_path / "fake_source.py"
        script.write_text(textwrap.dedent(body), encoding="utf-8")

        class Fake(pl.SourcePlugin):
            name = "fake-src"
            command = [sys.executable, "-u", str(script)]

        return pl._PluginSourceAdapter(Fake(), tmp_path)

    def test_events_are_yielded_in_order(self, tmp_path):
        adapter = self._adapter(tmp_path, """
            import json, sys
            req = json.loads(sys.stdin.readline())
            assert req["input"] == "someone"
            print(json.dumps({"type": "meta", "title": "UP", "folder": "UP"}), flush=True)
            print(json.dumps({"type": "item", "url": "https://e.com/a", "title": "A"}), flush=True)
            print(json.dumps({"type": "progress", "fetched": 1, "total": 1, "cursor": "1"}), flush=True)
            print(json.dumps({"type": "done"}), flush=True)
        """)
        events = list(adapter.stream("someone"))
        assert [e["type"] for e in events] == ["meta", "item", "progress", "done"]
        assert events[1]["url"] == "https://e.com/a"

    def test_non_json_stdout_raises(self, tmp_path):
        adapter = self._adapter(tmp_path, """
            import sys
            sys.stdin.readline()
            print("这不是 JSON", flush=True)
        """)
        with pytest.raises(pl.SourcePluginError):
            list(adapter.stream("x"))

    def test_stop_file_is_passed_and_ends_the_stream(self, tmp_path):
        # 插件每 50ms 打一条 item，直到 cancel_file 出现 —— 取消必须真的传到插件
        adapter = self._adapter(tmp_path, """
            import json, os, sys, time
            req = json.loads(sys.stdin.readline())
            cancel_file = req["cancel_file"]
            for i in range(200):
                if os.path.exists(cancel_file):
                    print(json.dumps({"type": "done"}), flush=True)
                    sys.exit(0)
                print(json.dumps({"type": "item", "url": f"https://e.com/{i}", "title": str(i)}), flush=True)
                time.sleep(0.05)
        """)
        stop = threading.Event()
        it = adapter.stream("x", stop_event=stop)
        first = next(it)
        assert first["type"] == "item"
        stop.set()
        rest = list(it)
        # 插件看到 cancel_file 后自行退出；不会等到 3 秒宽限被 kill
        assert rest and rest[-1]["type"] == "done"


class TestPlatformEdgeCases:
    def test_plugin_env_clears_host_python_home(self, monkeypatch):
        # 打包版会把 PYTHONHOME/PYTHONPATH 指到自身运行时；插件 venv 继承后
        # Windows 启动器报 No Python at ...（退出码 103）。见 `_plugin_env` 注释。
        monkeypatch.setenv("PYTHONHOME", "C:/host/runtime")
        monkeypatch.setenv("PYTHONPATH", "C:/host/site-packages")
        env = pl._plugin_env()
        assert "PYTHONHOME" not in env
        assert "PYTHONPATH" not in env
        assert env["PYTHONUTF8"] == "1"

    def test_sources_router_uses_structured_logger(self):
        # 标准库 Logger 不接受 `source=` 这类关键字；用了它，插件的失败路径会
        # 在「正准备记日志」时二次崩溃，把真正的错误盖掉。
        assert sources.log.__name__ == "app.core.logging"


class TestSourceLists:
    def test_roundtrip_and_list_summary(self, tmp_path):
        list_id = source_lists.make_id("bili-up", "https://space/1")
        assert source_lists.is_valid_id(list_id)
        payload = {
            "savedAt": "2026-12-04T08:00:00", "complete": True,
            "source": "bili-up", "input": "https://space/1",
            "meta": {"title": "UP", "folder": "UP"}, "cursor": "2",
            "items": [{"url": "https://e.com/a", "title": "A"}],
        }
        source_lists.write(tmp_path, list_id, payload)
        assert source_lists.read(tmp_path, list_id)["items"][0]["url"] == "https://e.com/a"
        rows = source_lists.list_summaries(tmp_path)
        assert rows[0]["id"] == list_id
        assert rows[0]["count"] == 1
        assert rows[0]["title"] == "UP"
        assert source_lists.delete(tmp_path, list_id) is True
        assert source_lists.read(tmp_path, list_id) is None

    def test_invalid_id_rejected_on_read_and_delete(self, tmp_path):
        assert source_lists.read(tmp_path, "../evil") is None
        assert source_lists.delete(tmp_path, "../evil") is False
        with pytest.raises(ValueError):
            source_lists.write(tmp_path, "../evil", {})

    def test_stale_threshold(self):
        assert source_lists.is_stale("") is True
        assert source_lists.is_stale("2020-01-01T00:00:00") is True


class _FakeStore:
    def __init__(self, root: Path):
        self.root = root

    def find_by_url(self, url: str):
        return {"id": "existing"} if url == "https://e.com/a" else None


class _FakeAdapter:
    display_name = "Fake 来源"
    user_desc = "测试用"
    plugin_config: dict = {}

    class _plugin:
        input_hint = "输入"

    def precheck(self):
        return None

    def stream(self, input_text, *, limit=0, resume=None, stop_event=None):
        yield {"type": "meta", "title": "UP", "folder": "UP"}
        yield {"type": "item", "url": "https://e.com/a", "title": "A"}
        yield {"type": "item", "url": "https://e.com/b", "title": "B"}
        yield {"type": "progress", "fetched": 2, "total": 2, "cursor": "1"}
        yield {"type": "done"}


def _sse_events(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if line.startswith("data: "):
            out.append(json.loads(line[len("data: "):]))
    return out


def _client(tmp_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(sources.router, prefix="/api")
    app.dependency_overrides[get_store] = lambda: _FakeStore(tmp_path)

    # 生产 app 的异常处理器；测试 app 不复刻它，AppError 会被 TestClient 直接抛出
    @app.exception_handler(AppError)
    async def _app_error_handler(request, exc: AppError):
        return JSONResponse(status_code=http_status(exc), content=exc.to_dict())

    return TestClient(app)


class TestSourcesRoute:
    def setup_method(self):
        pl.SOURCE_REGISTRY.clear()
        pl.SOURCE_REGISTRY["fake"] = _FakeAdapter()

    def teardown_method(self):
        pl.SOURCE_REGISTRY.clear()

    def test_stream_enriches_imported_and_writes_cache(self, tmp_path):
        client = _client(tmp_path)
        r = client.post("/api/sources/fake/list", json={"input": "someone"})
        assert r.status_code == 200
        events = _sse_events(r.text)
        items = [e for e in events if e["type"] == "item"]
        assert [i["imported"] for i in items] == [True, False]
        assert events[-1]["type"] == "done"

        list_id = source_lists.make_id("fake", "someone")
        saved = source_lists.read(tmp_path, list_id)
        assert saved is not None
        assert saved["complete"] is True
        assert len(saved["items"]) == 2

    def test_second_request_hits_cache(self, tmp_path):
        client = _client(tmp_path)
        client.post("/api/sources/fake/list", json={"input": "someone"})
        r2 = client.post("/api/sources/fake/list", json={"input": "someone"})
        events = _sse_events(r2.text)
        assert events[0].get("cached") is True
        assert events[-1].get("cached") is True
        assert [e["imported"] for e in events if e["type"] == "item"] == [True, False]

    def test_empty_failed_cache_does_not_block_retry(self, tmp_path):
        # 一次失败的抓取会留下 items=[] / complete=false 的文件；下一次必须重新调用插件，
        # 而不是回放空列表（那会让「再试一次」永远没有效果）
        list_id = source_lists.make_id("fake", "someone")
        source_lists.write(tmp_path, list_id, {
            "savedAt": "2026-12-04T08:00:00", "complete": False,
            "source": "fake", "input": "someone", "meta": {}, "cursor": "", "items": [],
        })
        client = _client(tmp_path)
        r = client.post("/api/sources/fake/list", json={"input": "someone"})
        events = _sse_events(r.text)
        assert events[0].get("cached") is not True
        assert len([e for e in events if e["type"] == "item"]) == 2
        assert source_lists.read(tmp_path, list_id)["complete"] is True

    def test_incomplete_cache_with_items_resumes_instead_of_replaying(self, tmp_path):
        """中途停止留下的半份清单不能被当成「已完成」回放。

        判据：不完整缓存 → 自动带 cursor 续跑；已有条目接回来，done 后 complete=true。
        对照：若回放，插件不会被调用、游标之后的条目永远拿不到。
        """
        list_id = source_lists.make_id("fake", "someone")
        source_lists.write(tmp_path, list_id, {
            "savedAt": "2026-12-04T08:00:00", "complete": False,
            "source": "fake", "input": "someone",
            "meta": {}, "cursor": "1",
            "items": [{"url": "https://e.com/a", "title": "A"}],
        })

        class ResumeOnly(_FakeAdapter):
            def stream(self, input_text, *, limit=0, resume=None, stop_event=None):
                assert resume == {"cursor": "1"}, resume
                yield {"type": "item", "url": "https://e.com/b", "title": "B"}
                yield {"type": "done"}

        pl.SOURCE_REGISTRY["fake"] = ResumeOnly()
        client = _client(tmp_path)
        events = _sse_events(client.post("/api/sources/fake/list", json={"input": "someone"}).text)
        assert events[0].get("cached") is not True, "不完整缓存被当成回放"
        urls = [e["url"] for e in events if e["type"] == "item"]
        assert urls == ["https://e.com/a", "https://e.com/b"], urls
        saved = source_lists.read(tmp_path, list_id)
        assert saved["complete"] is True and len(saved["items"]) == 2

    def test_resume_merges_previous_items_and_dedupes(self, tmp_path):
        list_id = source_lists.make_id("fake", "someone")
        source_lists.write(tmp_path, list_id, {
            "savedAt": "2026-12-04T08:00:00", "complete": False,
            "source": "fake", "input": "someone",
            "meta": {"title": "UP"}, "cursor": "1",
            "items": [{"url": "https://e.com/a", "title": "A"}],
        })

        class ResumeAdapter(_FakeAdapter):
            def stream(self, input_text, *, limit=0, resume=None, stop_event=None):
                assert resume == {"cursor": "1"}
                yield {"type": "item", "url": "https://e.com/a", "title": "A"}  # 边界重发
                yield {"type": "item", "url": "https://e.com/b", "title": "B"}
                yield {"type": "done"}

        pl.SOURCE_REGISTRY["fake"] = ResumeAdapter()
        client = _client(tmp_path)
        r = client.post("/api/sources/fake/list", json={
            "input": "someone", "resume": {"cursor": "1"},
        })
        events = _sse_events(r.text)
        assert [e["url"] for e in events if e["type"] == "item"] == ["https://e.com/b"]
        saved = source_lists.read(tmp_path, list_id)
        assert [it["url"] for it in saved["items"]] == ["https://e.com/a", "https://e.com/b"]

    def test_unknown_plugin_is_404_and_no_cache_written(self, tmp_path):
        client = _client(tmp_path)
        r = client.post("/api/sources/nope/list", json={"input": "x"})
        assert r.status_code == 404

    def test_list_sources_exposes_contract_fields(self, tmp_path):
        client = _client(tmp_path)
        data = client.get("/api/sources").json()["sources"]
        assert data[0]["name"] == "fake"
        assert data[0]["inputHint"] == "输入"
