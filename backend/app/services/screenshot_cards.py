"""按模型明确指定的内容分组组合原片截图；单图原样保留。"""

import re
import uuid
from pathlib import Path

from PIL import Image

from app.services.video_screenshots import card_image, timestamp


def combine_sections(markdown: str, root: Path, selection: list[dict] | None = None) -> str:
    images = re.compile(r"!\[([^\]]*)\]\((assets/screenshot_[^)]+\.jpg)\)")
    groups = re.compile(r"<!-- limo-screenshot-group: ([^\r\n]*?) -->\s*(.*?)<!-- /limo-screenshot-group -->", re.DOTALL)
    details = {timestamp(step["time"]): step for step in selection or []}

    def combine(text, matches, title):
        if len(matches) < 2:
            return text
        frames = []
        for index, match in enumerate(matches, 1):
            path = (root / match[2]).resolve()
            if not path.is_relative_to((root / "assets").resolve()):
                raise ValueError("截图路径无效")
            previous = [line.strip() for line in text[:match.start()].splitlines()
                        if line.strip() and not line.lstrip().startswith(("#", "![", "<!--", "*Content-"))]
            caption = details.get(match[1], {}).get("text") or (previous[-1] if previous else "")
            caption = re.sub(r"[*`#]", "", caption)[:200]
            with Image.open(path) as image:
                frames.append((image.convert("RGB"), f"{index}. {match[1]}  {caption}"))
        name = f"screenshot-card-{uuid.uuid4().hex[:12]}.png"
        card_image(frames, title=title).save(root / "assets" / name)
        text = text.replace(matches[0][0], f"![组合截图](assets/{name})", 1)
        for match in matches[1:]:
            text = text.replace(match[0], "", 1)
        return text

    # 正文模型显式分组优先；不以章节和固定张数推测关系。
    markdown = groups.sub(lambda group: combine(group[2], list(images.finditer(group[2])), group[1].strip()), markdown)
    planned: dict[str, list] = {}
    for match in images.finditer(markdown):
        title = details.get(match[1], {}).get("card")
        if title:
            planned.setdefault(title, []).append(match)
    for title, matches in planned.items():
        markdown = combine(markdown, matches, title)
    return markdown
