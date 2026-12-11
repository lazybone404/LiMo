import json

from app.routers.ingest import get_frame_quotes


def test_quote_nodes_include_end_times_for_new_and_old_sidecars(tmp_path):
    (tmp_path / "frame_subtitle.json").write_text(json.dumps({"lines": [
        {"t": 1.25, "until": 3.5, "text": "第一句"},
        {"start": 4, "end": 7.75, "text": "第二句"},
    ]}), encoding="utf-8")

    class Store:
        def get_transcript(self, _):
            return {"engine": "frame_subtitle"}

        def get_doc_dir(self, _):
            return tmp_path

    result = get_frame_quotes("tr_test", Store())
    assert result["quotes"] == [
        {"index": 0, "time": 1.25, "endTime": 3.5, "text": "第一句"},
        {"index": 1, "time": 4, "endTime": 7.75, "text": "第二句"},
    ]
