#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
标题翻译内部测试。

用法（在项目根 hubSpider/hubSpider 的父目录，或已设置 PYTHONPATH 时）:
    python spiders/test_title_translation.py           # 离线逻辑 + 依赖检查 + 翻译结果日志
    python spiders/test_title_translation.py --live  # 额外校验在线翻译必须成功

退出码: 0=全部通过, 1=存在失败
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from hubSpider.spiders.downloader import SpiderToolkit  # pyright: ignore[reportMissingImports]

try:
    from deep_translator import GoogleTranslator as _GoogleTranslator
except ImportError:
    _GoogleTranslator = None

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
)
logger = logging.getLogger("test_title_translation")


def _toolkit(**kwargs) -> SpiderToolkit:
    work = Path(__file__).resolve().parent.parent / "video"
    return SpiderToolkit(work, enable_translation=kwargs.pop("enable_translation", True), **kwargs)


def log_translation(title: str, result: str, *, tag: str = "", is_english: bool | None = None) -> None:
    """统一打印翻译前后对照。"""
    if is_english is not None:
        en_flag = "英文" if is_english else "非英文"
        logger.info("[%s] %s | 判定: %s", tag, title, en_flag)
    else:
        logger.info("[%s] 原文: %s", tag, title)
    if title == result:
        logger.info("       结果: %s （未变化）", result)
    else:
        logger.info("       结果: %s （已翻译）", result)
    logger.info("")


# ---------------------------------------------------------------------------
# 用例定义: (标题, 是否应判定为英文, 备注)
# ---------------------------------------------------------------------------
LOOKS_ENGLISH_CASES = [
    ("Anime cartoon", True, "纯英文"),
    ("Cartoon sex with mime", True, "纯英文多词"),
    ("KOREAN ADULT MOVIE - test", True, "英文大写"),
    ("韩国电影", False, "纯中文"),
    ("动漫 中文字幕", False, "中文为主"),
    ("A46 动漫 中文字幕", False, "中英混合且非 ASCII 足够"),
    ("", False, "空标题"),
    ("Hi", False, "英文单词不足 3 字母"),
]

# 用于展示真实翻译效果的样本（贴近 video_id.txt 常见标题）
TRANSLATION_SAMPLES = [
    ("Anime cartoon", "纯英文"),
    ("Cartoon sex with mime", "纯英文多词"),
    ("KOREAN ADULT MOVIE - test", "英文大写"),
    ("韩国电影", "纯中文"),
    ("动漫 中文字幕 小课", "中文为主"),
    ("A46 动漫 中文字幕", "中英混合"),
]


def run_looks_like_english_tests() -> list[str]:
    errors: list[str] = []
    tk = _toolkit()
    logger.info("--- 英文判定明细 ---")
    for title, expected, note in LOOKS_ENGLISH_CASES:
        got = tk._looks_like_english(title)
        display_title = title if title else "(空)"
        status = "OK" if got == expected else "FAIL"
        logger.info(
            "  [%s] %s | 期望英文=%s 实际=%s %s",
            note,
            display_title,
            expected,
            got,
            status,
        )
        if got != expected:
            errors.append(f"[英文判定] {note}: {title!r} 期望={expected} 实际={got}")
    logger.info("")
    return errors


def run_disabled_translation_test() -> list[str]:
    errors: list[str] = []
    tk = _toolkit(enable_translation=False)
    if tk._translator is not None:
        errors.append("[关闭翻译] enable_translation=False 时 translator 应为 None")
    title = "Anime cartoon"
    out = tk.translate_title_if_english(title)
    log_translation(title, out, tag="关闭翻译")
    if out != title:
        errors.append(f"[关闭翻译] 应保留原文，实际={out!r}")
    return errors


def run_mock_translation_test() -> list[str]:
    errors: list[str] = []
    tk = _toolkit(enable_translation=True)
    mock_translator = MagicMock()
    mock_translator.translate.return_value = "动漫卡通"

    with patch.object(tk, "_translator", mock_translator):
        title = "Anime cartoon"
        out = tk.translate_title_if_english(title)
        log_translation(title, out, tag="Mock翻译")
        if out != "动漫卡通":
            errors.append(f"[Mock翻译] 期望 '动漫卡通'，实际={out!r}")
        if not mock_translator.translate.called:
            errors.append("[Mock翻译] 未调用 translate()")

        mock_translator.translate.reset_mock()
        out2 = tk.translate_title_if_english(title)
        log_translation(title, out2, tag="Mock缓存第2次")
        if out2 != "动漫卡通":
            errors.append(f"[Mock缓存] 第二次结果异常: {out2!r}")
        if mock_translator.translate.called:
            errors.append("[Mock缓存] 命中缓存后不应再次 translate")

        cn_title = "韩国电影"
        cn = tk.translate_title_if_english(cn_title)
        log_translation(cn_title, cn, tag="Mock中文跳过")
        if cn != cn_title:
            errors.append(f"[Mock中文跳过] 中文标题不应被改: {cn!r}")
    return errors


def run_dependency_check() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if _GoogleTranslator is None:
        warnings.append(
            "[依赖] 未安装 deep-translator，线上翻译不可用。请执行: pip install deep-translator"
        )
        logger.info("  deep-translator: 未安装")
    else:
        logger.info("  deep-translator: 已安装")
        tk = _toolkit()
        if tk._translator is None:
            errors.append("[依赖] 已安装 deep-translator 但 _translator 初始化失败")
            logger.info("  翻译器初始化: 失败")
        else:
            logger.info("  翻译器初始化: 成功 (target=zh-CN)")
    return errors, warnings


def run_translation_preview(*, strict: bool = False) -> list[str]:
    """
    对 TRANSLATION_SAMPLES 执行真实翻译并打印结果。
    strict=True 时（--live）英文标题必须译出中文，否则记为失败。
    """
    errors: list[str] = []
    if _GoogleTranslator is None:
        logger.info("  跳过：未安装 deep-translator")
        return errors

    tk = _toolkit(enable_translation=True)
    if tk._translator is None:
        msg = "翻译器未初始化"
        logger.info("  %s", msg)
        if strict:
            errors.append(f"[翻译预览] {msg}")
        return errors

    logger.info("--- 翻译结果明细 ---")
    for title, note in TRANSLATION_SAMPLES:
        is_en = tk._looks_like_english(title)
        try:
            result = tk.translate_title_if_english(title)
        except Exception as exc:
            logger.info("[%s] %s", note, title)
            logger.info("       结果: 异常 %s", exc)
            logger.info("")
            if strict and is_en:
                errors.append(f"[翻译预览] {title!r} 异常: {exc}")
            continue

        log_translation(title, result, tag=note, is_english=is_en)

        if strict and is_en:
            if result == title:
                errors.append(f"[在线翻译] {title!r} 未变化（可能无网络或 Google 不可用）")
            elif not any("\u4e00" <= ch <= "\u9fff" for ch in result):
                errors.append(f"[翻译预览] {title!r} -> {result!r} 结果中无中文字符")

    return errors


def main() -> int:
    # Windows 控制台尽量使用 UTF-8 输出
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="标题翻译内部测试")
    parser.add_argument(
        "--live",
        action="store_true",
        help="严格校验在线翻译（需网络）",
    )
    args = parser.parse_args()

    logger.info("=" * 60)
    logger.info("标题翻译内部测试")
    logger.info("=" * 60)

    all_errors: list[str] = []
    all_warnings: list[str] = []

    logger.info("\n[1/5] 英文标题判定 (_looks_like_english)")
    errs = run_looks_like_english_tests()
    all_errors.extend(errs)
    logger.info("  用例数: %s, 失败: %s", len(LOOKS_ENGLISH_CASES), len(errs))

    logger.info("\n[2/5] 关闭翻译 (ENABLE_TRANSLATION=False 等价)")
    errs = run_disabled_translation_test()
    all_errors.extend(errs)
    logger.info("  失败: %s", len(errs))

    logger.info("\n[3/5] Mock 翻译与缓存")
    errs = run_mock_translation_test()
    all_errors.extend(errs)
    logger.info("  失败: %s", len(errs))

    logger.info("\n[4/5] 依赖检查")
    errs, warns = run_dependency_check()
    all_errors.extend(errs)
    all_warnings.extend(warns)
    for w in warns:
        logger.info("  警告: %s", w)
    logger.info("  失败: %s", len(errs))

    logger.info("\n[5/5] 翻译结果预览")
    if _GoogleTranslator is None:
        logger.info("  未安装 deep-translator，无法展示真实翻译结果")
    else:
        errs = run_translation_preview(strict=args.live)
        all_errors.extend(errs)
        logger.info("  失败: %s", len(errs))
        if not args.live:
            logger.info("  （当前为预览模式；加 --live 将严格校验英文必须译出中文）")

    logger.info("\n" + "=" * 60)
    if all_warnings:
        for w in all_warnings:
            logger.info("警告: %s", w)
    if all_errors:
        logger.info("失败 %s 项:", len(all_errors))
        for e in all_errors:
            logger.info("  - %s", e)
        logger.info("结果: 未通过")
        return 1

    logger.info("结果: 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
