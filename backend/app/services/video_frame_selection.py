"""先依据转录和概览定位，再核对动作前后的候选画面。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.llm import LLMService
from app.llm.errors import CancelledError
from app.services.frame_subtitle import media_info
from app.services.video_screenshots import frame_image, timestamp


def _json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].removesuffix("```").strip()
    return json.loads(text)


def _grid(video: str, times: list[float], width: int, region=None) -> str:
    images = [frame_image(video, at) for at in times]
    if region:
        views = []
        for image in images:
            detail = image.crop((round(image.width * region[0]), round(image.height * region[1]),
                                 round(image.width * region[2]), round(image.height * region[3])))
            overview = ImageOps.contain(image, (width, 480))
            detail = ImageOps.contain(detail, (width, 480))
            view = Image.new("RGB", (width * 2, max(overview.height, detail.height)), "#182130")
            view.paste(overview, (0, 0))
            view.paste(detail, (width, 0))
            views.append(view)
        images = views
        width *= 2
    height = round(width * images[0].height / images[0].width)
    columns = min(3, len(images))
    grid = Image.new("RGB", (columns * width, ((len(images) + columns - 1) // columns) * (height + 28)), "#182130")
    draw = ImageDraw.Draw(grid)
    font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 21)
    for index, (image, at) in enumerate(zip(images, times)):
        x, y = index % columns * width, index // columns * (height + 28)
        grid.paste(ImageOps.contain(image, (width, height)), (x, y + 28))
        draw.text((x + 5, y), f"{index}  {timestamp(at)}", fill="#ffe59d", font=font)
    buffer = io.BytesIO()
    grid.save(buffer, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


async def _load_grid(*args) -> str:
    task = asyncio.create_task(asyncio.to_thread(_grid, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Windows 抽帧仍持有文件时不能删除临时视频，等本组取帧结束再清理。
        await task
        raise


async def select_frames(video: str, raw_text: str, llm_config: dict, cancel=None) -> dict:
    duration, _, _ = await asyncio.to_thread(media_info, Path(video))
    llm = LLMService({"llm": llm_config})
    if not llm.supports_vision:
        raise ValueError("按需查看画面需要支持图片输入的模型")
    usage = {}

    def collect(value):
        for key in ("prompt_tokens", "completion_tokens"):
            usage[key] = usage.get(key, 0) + (value.get(key) or 0)

    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise CancelledError("操作已取消")

    try:
        check_cancel()
        overview_times = [round(duration * (i + .5) / 12, 1) for i in range(12)]
        overview = await _load_grid(video, overview_times, 384)
        plan = _json(await llm.call(
            "根据带时间轴的转录和概览，判断哪些内容值得用真实画面制成卡片。"
            "卡片由内容决定：教程可以用步骤卡，变化可以用前后对比，作品或实验可以用结果卡，"
            "结构和数据可以用讲解卡。不要求所有视频都是教程，也不要求每段都有卡。"
            "共同说明同一过程、变化或主题的画面使用相同的 card 标题；单张够用时独立展示，不强行分组。"
            "card 是组合主题，不是每张图片的名字。同一教程中的连续操作共用主题，不要给每次点击分别起一个 card 标题。"
            "覆盖整片重点，最多选择 8 张有信息价值的画面；纯口述且没有画面价值时返回空 steps。"
            "只返回 JSON {\"steps\":[{\"time\":估计的秒数,\"start\":动作片段起点秒数,"
            "\"end\":片段终点秒数,\"card\":\"卡片标题\",\"region\":[左,上,右,下],\"text\":\"画面必须显示的内容\"}]}。"
            "region 是需要放大核对的区域，坐标归一化为0到1。根据实际布局定位，不能预设菜单或图层的位置。"
            "start 和 end 需覆盖完整动作，避免仅凭稀疏概览猜一个精确秒数。"
            "无值得保留的画面时返回空 steps。视频时长 " + str(duration) + " 秒。\n转录\n" + raw_text[:48000],
            image_urls=[overview], max_tokens=1800, max_continuations=0,
            cancel_event=cancel, on_usage=collect, disable_thinking=True,
        ))
        steps = plan.get("steps")
        if not isinstance(steps, list):
            raise ValueError("选帧模型没有返回步骤列表")
        limit = asyncio.Semaphore(2)

        async def verify_step(step):
            async with limit:
                check_cancel()
                at = float(step["time"])
                if not math.isfinite(at) or not 0 <= at < duration:
                    return None
                start = max(0, float(step.get("start", at - 4)))
                end = min(duration - .1, float(step.get("end", at + 4)))
                if not math.isfinite(start) or not math.isfinite(end) or end < start:
                    return None
                text = str(step.get("text", ""))[:200]
                region = step.get("region")
                if not (isinstance(region, list) and len(region) == 4
                        and all(isinstance(value, (int, float)) and math.isfinite(value) for value in region)
                        and 0 <= region[0] < region[2] <= 1 and 0 <= region[1] < region[3] <= 1):
                    region = None
                times = sorted({round(start + (end - start) * i / 8, 1) for i in range(9)})
                # 先找操作发生的位置，再缩到亚秒范围验证完成状态。
                for pass_index in range(3):
                    check_cancel()
                    final = pass_index == 2 or (times[-1] - times[0]) <= 4
                    frame_urls = ([await _load_grid(video, [time], 960) for time in times] if final
                                  else [await _load_grid(video, times, 640, region)])
                    instruction = (
                        "选择最清楚地证明该步操作或完成状态的画面。"
                        "如果描述要求展开菜单，就要看到选项；如果要求删除，就要看到多余片段消失。"
                        "删除片段必须看到轨道上只有需要保留的一段，黑色预览区不能证明删除。"
                        "涂色等其他操作按其自身画面判断。没有相符的画面时 candidate 返回 null。"
                        if final else
                        "这是定位阶段。从候选中选最接近该操作的画面，下一轮会补看附近画面。"
                    )
                    result = _json(await llm.call(
                        ("现在每张输入图片对应一个候选，candidate 按输入顺序从0开始编号，忽略图片内的0编号，时间仅作定位。"
                         if final else "每格左上角先是从0开始的 candidate 编号，后面是原片时间。每格左侧是完整画面，右侧是辅助放大区域。")
                        + instruction +
                        '只返回 JSON {"candidate":编号或null,"text":"客观描述选中画面的状态"}。操作要求：'
                        + text,
                        image_urls=frame_urls, max_tokens=350, max_continuations=0,
                        cancel_event=cancel, on_usage=collect, disable_thinking=True,
                    ))
                    candidate = result.get("candidate")
                    if not isinstance(candidate, int) or isinstance(candidate, bool) or not 0 <= candidate < len(times):
                        return None
                    at = times[candidate]
                    if final:
                        for attempt in range(2):
                            check_cancel()
                            single = await _load_grid(video, [at], 1280)
                            checked = _json(await llm.call(
                                "只检查这一张原片画面是否已经满足要求，不把讲解或字幕当作完成证据。"
                                "输入框必须能读到实际值；展开菜单必须看到选项，不能只看到下拉箭头。"
                                "看不清或状态未完成时 matches 返回 false。"
                                '只返回 JSON {"matches":true或false,"text":"简短客观的画面状态，不写符合要求等核对措辞"}。要求：' + text,
                                image_urls=[single], max_tokens=250, max_continuations=0,
                                cancel_event=cancel, on_usage=collect, disable_thinking=True,
                            ))
                            if checked.get("matches") is True:
                                selected = {"time": at, "text": str(checked.get("text", text))[:200], "region": region}
                                if step.get("card"):
                                    selected["card"] = str(step["card"])[:80]
                                return selected
                            if attempt == 0:
                                times = sorted({round(start + (end - start) * i / 8, 1) for i in range(9)} - {at})
                                if not times:
                                    return None
                                frame_urls = [await _load_grid(video, [time], 960) for time in times]
                                retry = _json(await llm.call(
                                    "上次选帧不满足要求：" + str(checked.get("text", "")) +
                                    "。这些图片按输入顺序从0编号，忽略图片内编号。在原始片段中重新选择，不能把字幕或讲解当作完成证据。"
                                    '只返回 JSON {"candidate":编号或null}。要求：' + text,
                                    image_urls=frame_urls, max_tokens=100, max_continuations=0,
                                    cancel_event=cancel, on_usage=collect, disable_thinking=True,
                                ))
                                candidate = retry.get("candidate")
                                if not isinstance(candidate, int) or isinstance(candidate, bool) or not 0 <= candidate < len(times):
                                    return None
                                at = times[candidate]
                        return None
                    span = 2 if pass_index == 1 else max(2, (times[-1] - times[0]) / 8)
                    # 后续候选围绕刚定位的帧展开，最终保留半秒间隔。
                    times = sorted({round(max(0, min(duration - .1, at + span * (i - 4) / 4)), 1)
                                    for i in range(9)})
                return None

        tasks = [asyncio.create_task(verify_step(step)) for step in steps[:8]]
        try:
            results = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        refined = [step for step in results if step is not None]
        unique = {step["time"]: step for step in refined}
        return {"steps": [unique[t] for t in sorted(unique)], "usage": usage, "model": llm.model,
                "plan": steps}
    finally:
        await llm.aclose()
