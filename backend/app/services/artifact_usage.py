"""按现存产物版本汇总文件头中的用量，不读取正文或重算历史价格。"""

from datetime import date, timedelta

from app.core.transcript_meta import parse_artifact_meta
from app.storage.store import markdown_version_path


def summary(store, days: int) -> dict:
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    models, dates = {}, {}
    for doc in store.list_transcripts():
        folder = store.get_doc_dir(doc["id"])
        if folder is None:
            continue
        for entry in store.list_markdown_entries(doc["id"]):
            path = markdown_version_path(folder, entry.get("mode", ""), entry.get("version", 0))
            try:
                with path.open("rb") as stream:
                    header = stream.readline().decode("utf-8-sig").rstrip("\r\n")
                    head = parse_artifact_meta(header)[0] or {}
            except FileNotFoundError:
                continue
            generated = head.get("generated") or {}
            day = str(generated.get("generatedAt") or entry.get("createdAt") or "")[:10]
            usage = generated.get("usage")
            if not usage or not since <= day <= date.today().isoformat():
                continue
            model = generated.get("model") or "未知模型"
            for groups, key in ((models, model), (dates, day)):
                row = groups.setdefault(key, {"input": 0, "output": 0, "turns": 0,
                                               "cached": None, "reasoning": None, "cost": 0})
                row["turns"] += 1
                for field in ("input", "output", "cached", "reasoning"):
                    if usage.get(field) is not None:
                        row[field] = (row[field] or 0) + usage[field]
                row["cost"] = (round(row["cost"] + usage["cost"], 6)
                               if row["cost"] is not None and usage.get("cost") is not None else None)
    return {
        "models": [{"provider": "", "model": key, **row} for key, row in
                   sorted(models.items(), key=lambda item: -(item[1]["input"] + item[1]["output"]))],
        "days": [{"date": key, **row} for key, row in sorted(dates.items())],
    }
