"""
Generator — LLM 生成编排器

职责：接收准备好的内容 → 构建 prompt → 调用 LLM → 后处理 → 返回 MarkdownView。
内容准备（VL/图片剥离/截断）已下沉到 ContentPreparer，
prompt 构建已下沉到 PromptBuilder。
"""

import asyncio
import logging
import os
import tempfile
import uuid
from pathlib import Path

from app.core.pricing import usage_record
from app.services.screenshot_planner import plan_screenshots
from app.services.subtitle_montage import SOURCE_RANGE_RE, render_source_ranges
from app.core.types import MarkdownView, Style, GenerateMode
from app.generation.effort import effort_for
from app.generation.prompts import coerce_style
from app.generation.quality_revise import revise as revise_quality
from app.generation.reference_compressor import compress_references_if_needed
from app.llm.service import LLMService
from app.services.chart_renderer import render_charts


async def _revise_notes(llm, content: str, *, cancel_event=None) -> str:
    """成稿检查与定点修订。**失败不销毁原稿** —— 修订是加分项，不是生成的一部分。

    ⚠️ 只作用于 notes。整理版（polished）是对原文的忠实整理，改写句子就破坏了
    「忠实」这个承诺；xlsx 那条路两个产物共用同一份内容，改它等于同时改整理版。
    ⚠️ 异常在这里被吞成一条 warning：修订挂了而整篇笔记生成失败，是拿主要价值
    换次要价值。日志里留痕，不静默。
    """
    try:
        result = await revise_quality(llm, content, cancel_event=cancel_event)
    except Exception as e:                                   # noqa: BLE001
        logger.warning("质量修订失败，保留原稿 | %s", e)
        return content
    return result.content


def _coerce_style(style: str) -> Style:
    """外部传入的 style 字符串 → `Style` 枚举。

    ⚠️ 判据已收敛到 `prompts.notes_styles.py::coerce_style`（P1-05）：本函数此前
    自带一份「不认识的值 → `DETAILED`」的兜底，与 HTTP 侧（→ `plain`）**不同源**
    —— 同一个非法输入，走流式与非流式两条路得到不同风格，而两侧都不报错。

    ⚠️ 那段「回退 `DETAILED` 而非新默认档 `PLAIN`，因为这是兜底不是默认值的第二处
    定义」的旧论证**已废弃**：兜底值与默认值不同，等于说「传一个不存在的档」比
    「不传」更严谨详细。理由详见 `coerce_style` 的 docstring。

    ⚠️ 那段逻辑此前在本文件里**逐字重复了 5 次**（且 5 处全都没有归一）——
    模式 #54：同一逻辑 ≥3 次即抽。

    `coerce_style` 的返回值由 `Style` 枚举的合法集派生，故这里的 `Style(...)`
    **不可能**抛 `ValueError`。
    """
    return Style(coerce_style(style))

logger = logging.getLogger(__name__)

MAX_TOKENS = 65536


# ── 后处理（模块级工具函数） ──

def _post_process_content_markers(markdown: str) -> str:
    """Content-[mm:ss] 标记由前端渲染为时间戳 badge，后端不做替换。
    仅移除可能残留的前导 *（避免被 markdown 解析为斜体）。"""
    import re
    return re.sub(r'\*(Content-\[\d{1,2}:\d{1,2}\])', r'\1', markdown)


def _screenshot_fail_note(ts: float) -> str:
    """截图失败提示文本（替换标记，零残留）。

    ⚠️ 与 `chart_renderer._fail_note` 同形态、同纪律：失败的**标记必然被替换**——
    成功的产物里有引用、失败的产物里有原因，永不留下内部标记（P1-07）。

    ⚠️ 不塞异常文本：ffmpeg 的报错是本机绝对路径 + 英文栈信息，而这段字符串要进
    **用户产物正文**（图表侧同理——它传的是中文校验原因，不是 `repr(e)`）。

    ⚠️ 用 `divmod` 重新格式化而不是把 `marker` 原样嵌进去：marker 的形态有四种
    （带不带括号、前导 `*` 有无），嵌进去会让失败提示**读起来千奇百怪**；失败提示
    应当形态一致。
    """
    mm, ss = divmod(int(max(ts, 0)), 60)
    return f"\n📸 截图生成失败（{mm:02d}:{ss:02d}）\n"


def _post_process_screenshots(markdown: str, video_path: str | None, doc_dir: str = "", as_card: bool = False) -> str:
    """将 *Screenshot-[mm:ss] 标记替换为 assets/xxx 相对路径截图引用"""
    if not video_path or not os.path.exists(video_path):
        markdown = SOURCE_RANGE_RE.sub("> 原片截图未生成：原片不可用。", markdown)
        from app.utils.screenshot_marker import extract_screenshot_timestamps
        for marker, ts in extract_screenshot_timestamps(markdown):
            markdown = markdown.replace(marker, _screenshot_fail_note(ts), 1)
        logger.warning("原片截图：无可用原片，已标出截图失败")
        return markdown
    if not doc_dir:
        # P1-9：无目标目录时跳过——写入随机 mkdtemp 会永久泄漏目录，且截图引用
        # （assets/xxx 相对路径）必然 404。宁可跳过替换也不写孤儿目录。
        logger.info("原片截图：无 doc_dir，跳过截图替换")
        return SOURCE_RANGE_RE.sub("> 原片截图未生成：没有可保存图片的文档目录。", markdown)

    try:
        from app.utils.screenshot_marker import extract_screenshot_timestamps
        from app.utils.video_helper import generate_screenshot

        has_ranges = as_card and SOURCE_RANGE_RE.search(markdown)
        if has_ranges:
            try:
                markdown = render_source_ranges(markdown, str(video_path), Path(doc_dir))
            except Exception as exc:
                logger.warning("来源字幕拼图生成失败：%s", exc)
                markdown = SOURCE_RANGE_RE.sub("> 原片截图未生成：无法读取原片或字幕区域，请重试。", markdown)

        matches = extract_screenshot_timestamps(markdown)
        if not matches:
            if not has_ranges:
                logger.info("原片截图：没有待处理的截图标记")
            return markdown

        logger.info("原片截图：找到 %d 个标记，开始 ffmpeg 抽帧", len(matches))
        output_dir = os.path.join(doc_dir, "assets")
        os.makedirs(output_dir, exist_ok=True)
        import json
        selection_path = Path(video_path + ".selection.json")
        allowed = None
        if selection_path.is_file():
            allowed = {step["time"] for step in json.loads(selection_path.read_text(encoding="utf-8"))["steps"]}
        for idx, (marker, ts) in enumerate(matches):
            try:
                if allowed is not None and ts not in allowed:
                    markdown = markdown.replace(marker, "\n> 该步骤没有经过画面核对的截图。\n", 1)
                    continue
                img_path = generate_screenshot(video_path, output_dir, ts, idx)
                filename = Path(img_path).name
                img_url = f"assets/{filename}"
                from app.services.video_screenshots import timestamp
                caption = timestamp(ts) if as_card else ""
                markdown = markdown.replace(marker, f"![{caption}]({img_url})", 1)
                logger.info("原片截图：%s → %s", marker, filename)
            except Exception as e:
                # P1-07：失败**必须替换标记**（此前只 logger.warning，标记原样留在正文）。
                # ⚠️ 而前端把 `Screenshot-[mm:ss]` 渲染成橙色「📷 截图标」badge
                # （`markdown-components.tsx:237`）——于是失败的产物**看起来与成功的
                # 一模一样**，只是点了没反应。用户无从知道图没生成、更不知道要重跑。
                logger.warning("截图生成失败 ts=%ds: %s", ts, e)
                markdown = markdown.replace(marker, _screenshot_fail_note(ts), 1)

        if as_card:
            from app.services.screenshot_cards import combine_sections
            selection = json.loads(selection_path.read_text(encoding="utf-8"))["steps"] if selection_path.is_file() else None
            markdown = combine_sections(markdown, Path(doc_dir), selection)
        return markdown
    except Exception as e:
        logger.warning("截图后处理失败: %s", e)
        return markdown


# ── Generator ──

class Generator:
    """LLM 生成编排器。依赖 ContentPreparer + PromptBuilder + LLMService。"""

    def __init__(
        self,
        llm_service: LLMService,
        content_preparer,   # ContentPreparer
        prompt_builder,     # PromptBuilder
        config: dict | None = None,
    ):
        self._llm = llm_service
        self._prep = content_preparer
        self._prompts = prompt_builder
        # OCRPreprocessor 需要完整 config（LLM Key / 引擎配置）— 之前未初始化导致 OCR 路径 AttributeError
        self.config = config or {}

    # ── 公开接口 ──

    def _usage_of(self, tokens: dict, include_selection: bool = False) -> dict:
        """LLMService 回调的原始 token 数 → 自证头的 `generated.usage`（含金额）。

        单价从 `self.config` 的已启用模型条目查（用户填的每百万 token 价），查不到
        就没有 `cost` 键——**不拿 0 冒充「不花钱」**（见 `core/pricing.py`）。
        """
        tokens = dict(tokens)
        if include_selection:
            for key, value in getattr(self._prep, "selection_usage", {}).items():
                tokens[key] = (tokens.get(key) or 0) + value
        return usage_record(
            tokens.get("prompt_tokens"), tokens.get("completion_tokens"),
            config=self.config, provider=self._llm.provider, model=self._llm.model, details=tokens)

    async def generate(
        self,
        raw_text: str,
        title: str = "",
        style: str = "plain",
        source_type: str = "text",
        mode: str = "notes",
        formats: list[str] | None = None,
        vl_config: dict | None = None,
        user_notes: str = "",
        reference_texts: list[dict] | None = None,
        image_analyze: bool = False,
        image_optimize: bool = False,
        ocr_enabled: bool = False,
        ocr_model_id: int | None = None,
        video_direct: bool = False,
        doc_direct: bool = False,
        doc_path: str = "",
        reasoning_effort: str = "",
        cancel_event: asyncio.Event | None = None,
    ) -> MarkdownView:
        """生成单个产物（notes 或 polished）。

        reasoning_effort：用户档位（""/"low"/"high"/"max"），**原样透传**——
        实际下发值由 effort_for 按产物名算出（polished 恒低档），本方法不判档。
        doc_direct + doc_path：文档直传（PDF 原件随请求发给模型，本地正文不进 prompt）。
        """
        keep_refs = formats is not None and "images" in formats
        send_to_llm = bool(image_analyze)

        # OCR 预处理：图片→文字→塞回原文（prepare 之前，需要原始图片路径）
        processed_text = raw_text
        if ocr_enabled and ocr_model_id:
            from app.generation.ocr_preprocessor import OCRPreprocessor
            ocr = OCRPreprocessor(self.config, ocr_model_id)
            processed_text = await ocr.process(
                raw_text, self._prep.store_root, doc_dir=self._prep.doc_dir)

        clean_text, image_urls, video_path, document = await self._prep.prepare(
            processed_text, vl_config, keep_refs,
            send_to_llm=send_to_llm, optimize_images=image_optimize,
            video_direct=video_direct,
            doc_direct=doc_direct, doc_path=doc_path, cancel_event=cancel_event,
        )

        # 参考文件「原文 + 参考」超出模型上下文预算时先 LLM 摘要（装得下则原样返回，零成本）。
        # 参考文件只注入 notes —— polished 侧压缩纯属白花钱，直接跳过。
        if mode != "polished":
            reference_texts = await compress_references_if_needed(
                reference_texts, clean_text, self._llm, self.config,
                title=title, cancel_event=cancel_event)

        prompt = self._prompts.build(
            source_type, mode, clean_text, title, style, formats, user_notes,
            reference_texts=reference_texts,
        )

        logger.info("Generating %s...", mode)
        # 档位按产物名决策（mode 即 product：notes/polished），与流式路径同源
        effort = effort_for(mode, reasoning_effort, self._llm.supports_reasoning,
                            provider=self._llm.provider, model=self._llm.model)
        tokens: dict = {}
        try:
            content = await self._llm.call(
                prompt, image_urls=image_urls, document=document,
                max_tokens=MAX_TOKENS,
                temperature=0.7, max_continuations=3,
                cancel_event=cancel_event, reasoning_effort=effort,
                on_usage=tokens.update,
            )
            content = _post_process_content_markers(content)
            if source_type == "video":
                content = await plan_screenshots(self._llm, content, raw_text, formats, tokens,
                                                video_path, cancel_event)
            if formats and "screenshot" in formats and (video_path or vl_config):
                # P1-1：ffmpeg 抽帧放线程池，释放事件循环
                content = await asyncio.to_thread(
                    _post_process_screenshots, content, video_path, doc_dir=self._prep.doc_dir, as_card="screenshot_card" in formats)
            if formats and "chart" in formats:
                # P1-1：图表渲染放线程池，释放事件循环
                content = await asyncio.to_thread(render_charts, content, self._prep.doc_dir)
        finally:
            self._cleanup_video(video_path)

        return MarkdownView(
            id=f"md_{uuid.uuid4().hex[:12]}",
            transcript_id="",
            content=content,
            style=_coerce_style(style),
            mode=GenerateMode(mode) if mode in GenerateMode._value2member_map_ else GenerateMode.NOTES,
            # 自证头第②条「怎么来的」要记生成模型。它是**唯二**知道模型的地方
            # （另一个是 LLMService 自己），落盘侧（router）拿不到 —— 故在此就地填。
            # 此前该字段声明了却从无赋值（死字段），文档 §2「markdown 条目没有生成模型」
            # 说的就是它。
            generation_model=self._llm.model,
            usage=self._usage_of(tokens, include_selection=True),
        )

    async def generate_both(
        self,
        raw_text: str,
        title: str = "",
        style: str = "plain",
        source_type: str = "text",
        formats: list[str] | None = None,
        vl_config: dict | None = None,
        user_notes: str = "",
        reference_texts: list[dict] | None = None,
        image_analyze: bool = False,
        image_optimize: bool = False,
        ocr_enabled: bool = False,
        ocr_model_id: int | None = None,
        video_direct: bool = False,
        doc_direct: bool = False,
        doc_path: str = "",
        reasoning_effort: str = "",
        cancel_event: asyncio.Event | None = None,
    ) -> tuple[MarkdownView, MarkdownView]:
        """并行生成双产物（polished + notes）。Excel 生成 report + summary。

        reasoning_effort：用户档位（""/"low"/"high"/"max"），原样透传，实际下发值见
        effort_for。⚠️ 本方法内 prompt_a 产出 **polished**、prompt_b 产出 **notes**
        （与流式路径的 notes→polished 顺序相反）——档位**按产物名传，不按 a/b 位置传**。
        """
        keep_refs = formats is not None and "images" in formats
        send_to_llm = bool(image_analyze)

        # OCR 预处理：图片→文字→塞回原文（prepare 之前，需要原始图片路径）
        processed_text = raw_text
        if ocr_enabled and ocr_model_id:
            from app.generation.ocr_preprocessor import OCRPreprocessor
            ocr = OCRPreprocessor(self.config, ocr_model_id)
            processed_text = await ocr.process(
                raw_text, self._prep.store_root, doc_dir=self._prep.doc_dir)

        clean_text, image_urls, video_path, document = await self._prep.prepare(
            processed_text, vl_config, keep_refs,
            send_to_llm=send_to_llm, optimize_images=image_optimize,
            video_direct=video_direct,
            doc_direct=doc_direct, doc_path=doc_path, cancel_event=cancel_event,
        )

        # 参考文件超出模型上下文预算时先摘要（同上）。双产物里 reference 只注入 notes，
        # 但此路径必然包含 notes，故无需 mode 判断。
        # ⚠️ xlsx 例外：build_both 对 Excel 走专属分支（只出数据摘要），**不注入
        # reference_texts**（实测确认），压缩纯属白花钱——省掉一次几十秒的调用。
        if source_type != "xlsx":
            reference_texts = await compress_references_if_needed(
                reference_texts, clean_text, self._llm, self.config,
                title=title, cancel_event=cancel_event)

        prompt_a, prompt_b = self._prompts.build_both(
            source_type, clean_text, title, style, formats, user_notes,
            reference_texts=reference_texts,
        )

        # Excel 只需一个数据摘要产物（分析报告已移除——LLM 无法做数值分析）
        if source_type == "xlsx":
            logger.info("Generating Excel summary...")
            # Excel 摘要二者同源（`build_both` 对 xlsx 返回 `(sp, sp)`），按 notes 取档。
            # ⚠️ 「xlsx 只出一个产物」这条语义**成对**落在两个端点：这里靠 xlsx 分支
            # 只跑 `prompt_a`，流式那边靠 `routers/generate.py` 的 xlsx 闸门把 `_raw_mode`
            # 收成 `"notes"`。改一侧必须同时看另一侧 —— 此前流式侧**根本没有**这个闸门，
            # 而这条注释却写着「与流式路径一致」，于是它既描述不了流式（没有那回事），
            # 又让人不去检查流式（看起来已经一致）。
            effort = effort_for("notes", reasoning_effort, self._llm.supports_reasoning,
                                provider=self._llm.provider, model=self._llm.model)
            tokens: dict = {}
            try:
                content = await self._llm.call(
                    prompt_a, image_urls=image_urls, document=document,
                    max_tokens=MAX_TOKENS, temperature=0.7,
                    max_continuations=3, cancel_event=cancel_event,
                    reasoning_effort=effort, on_usage=tokens.update,
                )
                content = _post_process_content_markers(content)
            finally:
                self._cleanup_video(video_path)
            mv = MarkdownView(
                id=f"md_{uuid.uuid4().hex[:12]}", transcript_id="",
                content=content,
                style=_coerce_style(style),
                mode=GenerateMode.NOTES,
                generation_model=self._llm.model,
                usage=self._usage_of(tokens, include_selection=True),
            )
            polished = MarkdownView(
                id=f"md_{uuid.uuid4().hex[:12]}", transcript_id="",
                content=content,
                style=_coerce_style(style),
                mode=GenerateMode.POLISHED,
                generation_model=self._llm.model,
                usage=self._usage_of(tokens, include_selection=True),
            )
            return polished, mv

        logger.info("Generating polished + notes in parallel...")
        # ⚠️ 档位按**产物名**传，不按 a/b 位置传：本文件 prompt_a → polished、
        # prompt_b → notes（与流式路径 [notes, polished] 的顺序相反）。位置一旦弄混，
        # 就是把笔记的档位配到整理版上——而这里恰好有「曾解包反了导致两产物互换」的历史。
        _supports_reasoning = self._llm.supports_reasoning
        effort_a = effort_for("polished", reasoning_effort, _supports_reasoning,
                              provider=self._llm.provider, model=self._llm.model)
        effort_b = effort_for("notes", reasoning_effort, _supports_reasoning,
                              provider=self._llm.provider, model=self._llm.model)
        # ⚠️ 两个**独立**的累加器：两路并发跑在同一个 LLMService 实例上，共用一个
        # dict 会把 A 的用量记到 B 头上（而两边都「有数字」，不比没有更容易发现）。
        tokens_a: dict = {}
        tokens_b: dict = {}
        try:
            task_a = self._llm.call(
                prompt_a, image_urls=image_urls, document=document,
                max_tokens=MAX_TOKENS,
                temperature=0.7, max_continuations=3,
                cancel_event=cancel_event, reasoning_effort=effort_a,
                on_usage=tokens_a.update,
            )
            task_b = self._llm.call(
                prompt_b, image_urls=image_urls, document=document,
                max_tokens=MAX_TOKENS, temperature=0.7,
                max_continuations=3, cancel_event=cancel_event,
                reasoning_effort=effort_b, on_usage=tokens_b.update,
            )
            # P0-4：gather 默认遇单路异常立即传播 → 另一路成孤儿 task（烧 token 结果被丢弃 +
            # unhandled exception），finally 的 _cleanup_video 也可能在另一路运行时删视频。
            # return_exceptions 等两路全部完成（结果不孤立、不提前删视频），有异常则重抛首个。
            results = await asyncio.gather(task_a, task_b, return_exceptions=True)
            exc = next((r for r in results if isinstance(r, BaseException)), None)
            if exc is not None:
                raise exc
            content_a, content_b = results

            content_a = _post_process_content_markers(content_a)
            content_b = _post_process_content_markers(content_b)
            # 成稿检查与定点修订（notes 侧）。放在截图与图表渲染**之前**：
            # 那时正文还是模型原样写的几句话，没有混进图片路径与图表占位。
            content_b = await _revise_notes(self._llm, content_b, cancel_event=cancel_event)
            if source_type == "video":
                content_a = await plan_screenshots(self._llm, content_a, raw_text, formats, tokens_a,
                                                  video_path, cancel_event)
                content_b = await plan_screenshots(self._llm, content_b, raw_text, formats, tokens_b,
                                                  video_path, cancel_event)
            if formats and "screenshot" in formats and (video_path or vl_config):
                # P1-1：ffmpeg 抽帧放线程池（两路并行），释放事件循环
                content_a, content_b = await asyncio.gather(
                    asyncio.to_thread(_post_process_screenshots, content_a, video_path, doc_dir=self._prep.doc_dir, as_card="screenshot_card" in formats),
                    asyncio.to_thread(_post_process_screenshots, content_b, video_path, doc_dir=self._prep.doc_dir, as_card="screenshot_card" in formats),
                )
            if formats and "chart" in formats:
                # 图表只入 notes（content_b）——polished 也渲染会写同名 chart_N.png 覆盖 notes 图（P0-3）
                # P1-1：图表渲染放线程池，释放事件循环
                content_b = await asyncio.to_thread(render_charts, content_b, self._prep.doc_dir)
        finally:
            self._cleanup_video(video_path)

        polished = MarkdownView(
            id=f"md_{uuid.uuid4().hex[:12]}", transcript_id="",
            content=content_a,
            style=_coerce_style(style),
            mode=GenerateMode.POLISHED,
            generation_model=self._llm.model,
            usage=self._usage_of(tokens_a),
        )
        for key, value in getattr(self._prep, "selection_usage", {}).items():
            tokens_b[key] = tokens_b.get(key, 0) + value
        notes = MarkdownView(
            id=f"md_{uuid.uuid4().hex[:12]}", transcript_id="",
            content=content_b,
            style=_coerce_style(style),
            mode=GenerateMode.NOTES,
            generation_model=self._llm.model,
            usage=self._usage_of(tokens_b),
        )
        return polished, notes

    @staticmethod
    def _cleanup_video(video_path: str | None):
        if video_path:
            Path(video_path + ".selection.json").unlink(missing_ok=True)
        if video_path and os.path.exists(video_path):
            try:
                os.remove(video_path)
            except OSError:
                pass
            # P1-11：删视频后清空 VL 下载临时目录（vl_video_*），防目录泄漏
            _parent = os.path.dirname(video_path)
            if os.path.basename(_parent).startswith("vl_video_"):
                try:
                    os.rmdir(_parent)
                except OSError:
                    pass
