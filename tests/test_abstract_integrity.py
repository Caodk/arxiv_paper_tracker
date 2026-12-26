import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import translator
import utils
from models import SimplePaper


def test_daily_report_keeps_multiline_abstract_and_formulas():
    # 重现 SQG 日报：第一行以“使得”结尾，真正结论与唯一性位于后续行。
    abstract = "我们构造解，使得\n\n$$\n\\theta(t)\\notin H^\\sigma.\n$$\n\n该解在指定类别中唯一。"
    translation = f"**中文标题**: 测试标题\n\n**摘要翻译**: {abstract}"
    paper = SimplePaper(SimpleNamespace(
        title="Test Paper", authors=[], published="2026-10-08T14:10:59Z",
        tags=[], id="http://arxiv.org/abs/2610.12011v1", summary="Original abstract",
    ))
    with TemporaryDirectory() as directory:
        with patch.object(utils, "RESULTS_DIR", Path(directory)), patch(
            "utils.translate_abstract_with_deepseek", return_value=translation,
        ):
            path = utils.write_to_conclusion([(paper, "# 测试标题")], [], filename="daily.md")
        report = path.read_text(encoding="utf-8")
    assert f"**摘要翻译**: {abstract}" in report


def test_abstract_extraction_stops_before_next_field():
    translation = "**摘要翻译**:\n第一段。\n\n第二段。\n\n**备注**: 其他内容"
    assert utils._extract_abstract_translation(translation) == "第一段。\n\n第二段。"


def test_structured_translation_restores_original_math_without_model_escaping():
    paper = SimpleNamespace(
        title=r"On $H^s$", summary=r"We prove $\theta_0\in H^s$ and \[\theta(t)\notin H^\sigma.\]",
        get_short_id=lambda: "2610.12011v1",
    )
    client = MagicMock()
    client.structured_chat_completion_with_usage.return_value = (
        translator.StructuredAbstractTranslation(
            chinese_title="关于 ARXIV_MATH_0000",
            abstract_translation="我们证明 ARXIV_MATH_0001。\n\nARXIV_MATH_0002",
        ), {},
    )
    with patch("translator.get_ai_client", return_value=client):
        result = translator.translate_abstract_with_deepseek(paper, use_cache=False)
    prompt = client.structured_chat_completion_with_usage.call_args.kwargs["messages"][-1]["content"]
    assert paper.summary not in prompt
    assert "ARXIV_MATH_0002" in prompt
    assert result == "**中文标题**: 关于 $H^s$\n\n**摘要翻译**: 我们证明 $\\theta_0\\in H^s$。\n\n\\[\\theta(t)\\notin H^\\sigma.\\]"


def test_missing_formula_triggers_text_fallback_with_same_protection():
    paper = SimpleNamespace(title="SQG", summary=r"For $1<s<2$, we prove a theorem.", get_short_id=lambda: "sqg")
    client = MagicMock()
    client.structured_chat_completion_with_usage.return_value = (
        translator.StructuredAbstractTranslation(chinese_title="SQG", abstract_translation="被截断的摘要。"), {},
    )
    client.chat_completion.return_value = "**中文标题**: SQG\n\n**摘要翻译**: 对 ARXIV_MATH_0000，我们证明定理。"
    with patch("translator.get_ai_client", return_value=client):
        result = translator.translate_abstract_with_deepseek(paper, use_cache=False)
    assert "$1<s<2$" in result
    assert "ARXIV_MATH_0000" in client.chat_completion.call_args.kwargs["messages"][-1]["content"]


def test_inline_terms_can_follow_chinese_word_order_and_be_reused(tmp_path, monkeypatch):
    # 2612.37280v1 的标题与摘要中多次出现 hp，L² 在中文里常提前至「投影算子」之前。
    import cache
    from run_state import usable_result

    paper = SimpleNamespace(title="$hp$-error control", get_short_id=lambda: "2612.37280v1",
                            summary="We prove $hp$-approximation for $L^2$-projectors. This is $hp$-optimal.")
    client = MagicMock()
    client.structured_chat_completion_with_usage.return_value = (
        translator.StructuredAbstractTranslation(
            chinese_title="ARXIV_MATH_0000 误差控制",
            abstract_translation="对 ARXIV_MATH_0002 投影算子，证明 ARXIV_MATH_0001 逼近结果。该结果是 ARXIV_MATH_0003 最优的。"
        ), {}
    )
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(translator, "get_ai_client", lambda: client)
    result = translator.translate_abstract_with_deepseek(paper)
    assert result == "**中文标题**: $hp$ 误差控制\n\n**摘要翻译**: 对 $L^2$ 投影算子，证明 $hp$ 逼近结果。该结果是 $hp$ 最优的。"
    assert usable_result((2, (paper, result)))
    assert translator.translate_abstract_with_deepseek(paper) == result
    client.structured_chat_completion_with_usage.assert_called_once()
    client.chat_completion.assert_not_called()


@pytest.mark.parametrize("fallback", [False, True])
def test_2612_41104_reordered_formulas_survive_translation_and_cache(tmp_path, monkeypatch, fallback):
    # 2612.41104v1 的两次返回都把量词放在等式前、把源的个数放在误差阶前。
    import cache
    from run_state import usable_result

    paper = SimpleNamespace(
        title="Trial spaces", get_short_id=lambda: "2612.41104v1",
        summary=(r"$u_L+L_N$, $B$, $H$. $\bigcup_N(u_L+L_N)$, $\bigcup_N(L_N\cap B)$, $B$. "
                 r"$P_HL_N=H$ for large $N$, with $P_H$ projecting onto $H$. "
                 r"$P_HL_N=H\ne\{0\}$, $L_N$, $\|Q_N\|/\sqrt{1+\|Q_N\|^2}$, $Q_Ns$, $s$. "
                 r"An $O(N^{-1})$ bound for $N$ sources."),
    )
    abstract = ("{0}、{1}、{2}。{3}、{4}、{5}。对充分大的 {7}，有 {6}。{8} 投影到 {9}。"
                "{10}、{11}、{12}、{13}、{14}。使用 {16} 个源时，估计为 {15}。")
    masked = abstract.format(*(f"ARXIV_MATH_{i:04d}" for i in range(17)))
    client = MagicMock()
    if fallback:
        client.structured_chat_completion_with_usage.side_effect = ValueError("schema")
        client.chat_completion.return_value = "**中文标题**: 试探空间\n\n**摘要翻译**: " + masked
    else:
        client.structured_chat_completion_with_usage.return_value = (
            translator.StructuredAbstractTranslation(chinese_title="试探空间", abstract_translation=masked), {}
        )
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(translator, "get_ai_client", lambda: client)
    result = translator.translate_abstract_with_deepseek(paper)
    assert "对充分大的 $N$，有 $P_HL_N=H$。" in result
    assert result.endswith("使用 $N$ 个源时，估计为 $O(N^{-1})$。")
    assert "ARXIV_MATH_" not in result and usable_result((2, (paper, result)))
    assert translator.translate_abstract_with_deepseek(paper) == result
    client.structured_chat_completion_with_usage.assert_called_once()
    assert client.chat_completion.call_count == int(fallback)


@pytest.mark.parametrize("source, target", [
    ("$h$. Then $p$.", "{1}。再取 {0}。"),
    ("$h$ and $p$.", "{1}。再取 {0}。"),
    ("$h$. Then $p$.", "{1} 与 {0}。"),
    (r"$h$ and \cite{lemma}.", "{1} 与 {0}。"),
    ("$x=0$ and $y=1$.", "{1} 与 {0}。"),
    (r"$u_h$ for $0<h<1$.", "当 {1} 时，取 {0}。"),
    (r"$x≤1$; $y≥2$.", "先取 {1}，再取 {0}。"),
])
def test_formula_reordering_is_independent_of_punctuation_and_operators(source, target):
    paper = SimpleNamespace(title="Methods", summary=source)
    protected, parts = translator._protect_translation_math(paper)
    text = "**中文标题**: 方法\n\n**摘要翻译**: " + target
    expected = text.format(*parts.values())
    assert translator._restore_translation_math(text.format(*parts), parts, protected) == expected
    assert translator._restore_translation_math(text.format(*parts), parts) == expected
    assert translator.consistent_math(expected, paper)


def test_bad_math_diagnostic_and_plain_text_fallback(caplog):
    paper = SimpleNamespace(title="$h$", summary=r"\(p\) for $L^2$.", get_short_id=lambda: "example")
    client = MagicMock()
    client.structured_chat_completion_with_usage.return_value = (
        translator.StructuredAbstractTranslation(chinese_title="ARXIV_MATH_0000",
            abstract_translation="不写入日志 ARXIV_MATH_0001 ARXIV_MATH_0001 ARXIV_MATH_9999"), {}
    )
    client.chat_completion.return_value = "**中文标题**: ARXIV_MATH_0000\n\n**摘要翻译**: 对 ARXIV_MATH_0002 取 ARXIV_MATH_0001。"
    with patch("translator.get_ai_client", return_value=client):
        text = translator.translate_abstract_with_deepseek(paper, use_cache=False)
    assert text.endswith(r"对 $L^2$ 取 \(p\)。")
    assert "缺失 ['ARXIV_MATH_0002']" in caplog.text and "重复 ['ARXIV_MATH_0001']" in caplog.text
    assert "未知编号 ['ARXIV_MATH_9999']" in caplog.text and "不写入日志" not in caplog.text
    client.structured_chat_completion_with_usage.assert_called_once()
    client.chat_completion.assert_called_once()


@pytest.mark.parametrize("text", ["公式遗漏", "ARXIV_MATH_0000 ARXIV_MATH_0000", "\x05mathbb ARXIV_MATH_0000"])
def test_rejects_incomplete_or_corrupt_translation(text):
    with pytest.raises(ValueError):
        translator._restore_translation_math(text, {"ARXIV_MATH_0000": r"$\mathbb R^2$"})


def test_math_protection_handles_display_inline_and_escaped_dollar():
    summary = r"Cost \$5; $x$; $$\theta\in H^s$$; \(y\); \[z\]."
    paper = SimpleNamespace(title="ARXIV_MATH_ is literal text", summary=summary)
    protected, fragments = translator._protect_translation_math(paper)
    assert len(fragments) == 4
    assert r"\$5" in protected.summary
    assert translator._restore_translation_math(protected.summary, fragments) == summary


def test_old_translation_cache_is_not_reused():
    paper = SimpleNamespace(title="SQG", summary="A theorem.", get_short_id=lambda: "sqg")
    # 命中新版键也要有完整标题和摘要，格式不完整时应当重新翻译。
    valid = "**中文标题**: SQG 方程\n\n**摘要翻译**: 一个定理。"
    with patch("translator.get_cached_translation", return_value=valid) as get_cache, \
         patch("translator.get_ai_client", side_effect=AssertionError("缓存命中不能请求模型")):
        assert translator.translate_abstract_with_deepseek(paper) == valid
    assert get_cache.call_args.args == (translator.translation_key(paper),)
    assert get_cache.call_args.args[0] != "sqg:translation_v2_verbatim_math"

def test_invalid_translation_cache_does_not_block_recovery():
    paper = SimpleNamespace(title="SQG", summary="A theorem.", get_short_id=lambda: "sqg")
    valid = translator.StructuredAbstractTranslation(chinese_title="SQG 方程", abstract_translation="一个定理。")
    with patch("translator.get_cached_translation", return_value="**中文标题**: 缺失摘要"), \
         patch("translator.get_ai_client") as client, patch("translator.cache_translation") as save:
        client.return_value.structured_chat_completion_with_usage.return_value = (valid, {})
        result = translator.translate_abstract_with_deepseek(paper)
        assert translator.valid_translation(result)
        save.assert_called_once()
