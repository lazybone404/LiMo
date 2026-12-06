"""整理版不使用风格参数，但不能因为传了**合法风格**就刷 warning。

判据：`factual`（2026-11-13 加进笔记风格表）传进 `build_polish_prompt` 时
一条 warning 都不记；真正陌生的 key 仍要记 —— 后者保留区分力，否则「删掉
整段 warning」也能让第一条通过。
"""
import logging

from app.generation.prompt import build_polish_prompt


def test_valid_factual_style_does_not_warn(caplog):
    with caplog.at_level(logging.WARNING, logger="app.generation.prompt"):
        build_polish_prompt("正文内容", "标题", "factual", "video")
    assert "Polish style" not in caplog.text, caplog.text


def test_unknown_style_still_warns(caplog):
    with caplog.at_level(logging.WARNING, logger="app.generation.prompt"):
        build_polish_prompt("正文内容", "标题", "not_a_style", "video")
    assert "Polish style" in caplog.text, caplog.text
