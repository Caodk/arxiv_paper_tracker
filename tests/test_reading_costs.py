"""不需要凭据和网络的 AI 调用、公式保护和节流回归测试。"""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import analyzer
import audit_reading
import author_store
import cache
import config
import pdf_reader
import terminology
import translator


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "_COOLDOWNS", {})
    monkeypatch.setitem(config.PROVIDER_CONFIG["deepseek"], "api_key", "offline-test")
    monkeypatch.setattr(config, "completion", lambda **kw: pytest.fail("禁止联网"))
    config.start_runtime()
    yield
    config.start_runtime()


@pytest.fixture
def paper():
    return SimpleNamespace(title=r"Finite element methods in $H(\mathrm{curl})$",
                           summary=r"An estimate for $k$. See \eqref{bound}.",
                           authors=[SimpleNamespace(name="A. Author")], categories=["math.NA"],
                           get_short_id=lambda: "2612.10001v1")


def response(content="内容", finish="stop"):
    return {"model": "actual", "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}}


def error(code, description="busy", retry=None):
    exc = RuntimeError(description)
    exc.status_code = code
    exc.headers = {"Retry-After": retry}
    return exc


def client(*results):
    fake = config.AIClient("deepseek", "deepseek-v4-flash")
    fake.completion_fn = Mock(side_effect=results)
    return fake


def test_json_image_input_preserved_and_plain_mode_disabled(monkeypatch):
    monkeypatch.setattr(config, "ANALYSIS_THINKING_MODEL", "deepseek-v4-pro")
    fake = client(response('{"pages":[1]}'), response())
    blocks = pdf_reader.attach_images([{"role": "user", "content": "请分析"}],
                                       [pdf_reader.Material(3, "text", b"png")])
    parsed, usage, state = fake.structured_chat_completion_with_usage(
        messages=blocks, response_model=pdf_reader.PageSelection,
        thinking_mode=True, json_schema_prompt=True, return_response_state=True)
    assert parsed.pages == [1] and usage["total_tokens"] == 17
    args = fake.completion_fn.call_args.kwargs
    assert args["messages"][-1]["content"][2]["type"] == "image_url"
    assert args["model"] == "deepseek-v4-flash" and args["num_retries"] == 0
    assert state["thinking_applied"] and args["extra_body"]["thinking"]["type"] == "enabled"
    fake.chat_completion(blocks, thinking_mode=False)
    assert fake.completion_fn.call_args.kwargs["extra_body"]["thinking"]["type"] == "disabled"
    assert config.runtime_metrics()["total_tokens"] == 34


def test_transient_cooldown_and_recovery(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(config.time, "monotonic", lambda: now[0])
    waits = []

    def advance(delay):
        waits.append(delay)
        now[0] += delay

    monkeypatch.setattr(config.time, "sleep", advance)
    fake = client(error(429, retry="25"), error(503, retry="4"), response())
    assert fake.chat_completion([]) == "内容"
    assert waits == [25, 4] and fake.completion_fn.call_count == 3
    assert config.runtime_metrics()["retries"] == 2
    fake = client(error(429, retry="1200"))
    with pytest.raises(config.AITransientError):
        fake.chat_completion([])
    another = client(response())
    with pytest.raises(config.AITransientError):
        another.chat_completion([])
    another.completion_fn.assert_not_called()


@pytest.mark.parametrize("result,problem", [
    (error(401), config.AIConfigurationError),
    (error(429, "insufficient_quota"), config.AIConfigurationError),
    (error(413), config.AIInputTooLarge),
    (error(400, "maximum context length"), config.AIInputTooLarge),
    (response("部分输出", finish="length"), config.AIOutputTruncated),
])
def test_no_repeated_paid_attempts_for_known_errors(result, problem):
    fake = client(result)
    with pytest.raises(problem):
        fake.chat_completion([])
    fake.completion_fn.assert_called_once()


def test_time_guard_and_unsupported_images():
    fake = client(error(400, "does not support image inputs"))
    with pytest.raises(config.AIImageUnsupported):
        fake.chat_completion([{"role": "user", "content": [{"type": "image_url"}]}])
    config.start_runtime(2)
    with pytest.raises(config.AITransientError):
        fake.chat_completion([], timeout=20)
    fake.completion_fn.assert_called_once()


def test_author_a_can_bypass_classification_and_others_need_depth(tmp_path, paper, monkeypatch):
    names = tmp_path / "authors.json"
    entry = {"name": "A. Author", "force_priority_1": True, "reading_level": "A", "notes": "do-not-send"}
    names.write_text(json.dumps([entry]), encoding="utf-8")
    author_store.match_authors([paper], names)
    mock = Mock()
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: mock)
    assert analyzer.check_topic_relevance(paper)[0] == 1 and paper.reading_level == "A"
    mock.structured_chat_completion_with_usage.assert_not_called()
    entry.pop("reading_level")
    names.write_text(json.dumps([entry]), encoding="utf-8")
    author_store.match_authors([paper], names)
    mock.structured_chat_completion_with_usage.return_value = (
        analyzer.StructuredTopicClassification(priority=1, reason="离散方法",
                                               reading_level="B", reading_reason="有实验"), {})
    assert analyzer.check_topic_relevance(paper)[0] == 1
    assert paper.reading_level == "B" and paper.reading_reason == "有实验"
    assert "do-not-send" not in str(mock.structured_chat_completion_with_usage.call_args)
    assert analyzer.check_topic_relevance(paper)[0] == 1 and paper.reading_level == "B"
    mock.structured_chat_completion_with_usage.assert_called_once()
    with pytest.raises(ValueError):
        author_store.validate([{"name": "A", "reading_level": "A"}])


def test_wrong_grade_cache_and_invalid_model_result_never_downgrade(paper, monkeypatch):
    cache.cache_classification(analyzer.classification_key(paper), 1, "旧格式")
    fake = Mock()
    fake.structured_chat_completion_with_usage.side_effect = ValueError("schema")
    fake.chat_completion.return_value = "优先级1 - 没有阅读等级"
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: fake)
    with pytest.raises(RuntimeError):
        analyzer.check_topic_relevance(paper)
    assert cache.get_cached_classification(analyzer.classification_key(paper)) is None
    fake.chat_completion.return_value = "优先级1C - 外围 | 常规应用"
    assert analyzer.check_topic_relevance(paper) == (1, "外围")
    assert paper.reading_level == "C"


def test_formula_fields_counts_unknown_and_nested_environments(paper):
    paper.summary = (r"\begin{align*}u&=\begin{cases}1&x>0\\0&x\le0\end{cases}\end{align*}"
                     r" and \begin{equation} E=h^2\end{equation} with \cite{example}.")
    protected, parts = translator._protect_translation_math(paper)
    assert len(parts) == 4 and "cases" in list(parts.values())[1]
    a, b, c, d = parts
    good = f"**中文标题**: {a}\n\n**摘要翻译**: {b}，{c}，{d}"
    restored = translator._restore_translation_math(good, parts, protected)
    assert translator.consistent_math(restored, paper)
    # 换序后仍按编号回填完整环境，不能把标题和摘要里的公式互换。
    reordered = f"**中文标题**: {a}\n\n**摘要翻译**: {c}，{b}，{d}"
    swapped = translator._restore_translation_math(reordered, parts, protected)
    assert swapped.endswith(f"{parts[c]}，{parts[b]}，{parts[d]}")
    assert translator.consistent_math(swapped, paper)
    for bad in (good.replace(c, b), good + "ARXIV_MATH_7777", good.replace(b, "").replace(a, a + b),
                f"**中文标题**: {b}\n\n**摘要翻译**: {a}，{c}，{d}"):
        with pytest.raises(ValueError):
            translator._restore_translation_math(bad, parts, protected)
    assert not translator.consistent_math(restored + " $x$", paper)
    assert not translator.consistent_math(restored.replace(parts[c], parts[b]), paper)
    assert not translator.consistent_math(f"**中文标题**: {parts[b]}\n\n**摘要翻译**: {parts[a]}，{parts[c]}，{parts[d]}", paper)


def test_only_matching_glossary_and_specific_terms(tmp_path, monkeypatch, paper):
    groups, terms = terminology.matching_terms("Nedelec elements, scaled condition numbers, multiscale finite-element methods")
    assert {"maxwell", "multiscale", "enrichment"} <= set(groups)
    assert set(terms.values()) == {"Nédélec 元", "缩放条件数", "多尺度有限元方法"}
    requirements = translator._requirements(paper, False)
    assert "neural operator →" not in requirements
    assert translator.DOMAIN_REQUIREMENTS["learning"] not in requirements
    assert "finite element method → 有限元方法" in requirements
    old = translator.translation_key(paper)
    changed = tmp_path / "terminology.json"
    dictionary = json.loads(terminology.TERMS_PATH.read_text(encoding="utf-8"))
    dictionary["learning"]["neural operator"] = "神经网络算子"
    changed.write_text(json.dumps(dictionary), encoding="utf-8")
    monkeypatch.setattr(terminology, "TERMS_PATH", changed)
    assert old == translator.translation_key(paper)
    dictionary["finite_element"]["finite element method"] = "有限元法"
    changed.write_text(json.dumps(dictionary), encoding="utf-8")
    terminology._dictionary.cache_clear()
    assert old != translator.translation_key(paper)


def test_reuse_title_and_exact_local_copy(paper, monkeypatch):
    fake = Mock()
    monkeypatch.setattr(translator, "get_ai_client", lambda: fake)
    fake.structured_chat_completion_with_usage.return_value = (
        translator.StructuredAbstractTranslation(chinese_title="ARXIV_MATH_0000 中的有限元方法",
                                                abstract_translation="ARXIV_MATH_0001 的估计见 ARXIV_MATH_0002。"), {})
    full = translator.translate_abstract_with_deepseek(paper)
    assert translator.consistent_math(full, paper)
    assert translator.translate_abstract_with_deepseek(paper, True) == full.split("\n\n")[0]
    paper.title, paper.summary = "数值方法", r"得到 $h^2$ 阶估计。"
    assert translator.consistent_math(translator.translate_abstract_with_deepseek(paper), paper)
    fake.structured_chat_completion_with_usage.assert_called_once()
    assert config.runtime_metrics()["local_translations"] == 1


def test_offline_audit_cli_deduplicates_entries(tmp_path, capsys):
    entry = r"<entry><id>1v1</id><title>$k$</title><summary>Neural operators for $u$.</summary></entry>"
    xml = f'<feed xmlns="http://www.w3.org/2005/Atom">{entry}{entry}</feed>'
    (tmp_path / "2026-11-05-01.xml").write_text(xml, encoding="utf-8")
    (tmp_path / "other.xml").write_text("invalid", encoding="utf-8")
    assert audit_reading.main(["--atom", str(tmp_path), "--date", "2026-11-05"]) == 0
    info = json.loads(capsys.readouterr().out)["atom"]
    assert info["roundtrips"] == info["duplicates"] == info["entries"] == 1
    assert info["fragments"] == 2 and info["glossary_matches"] == 1


def test_first_parallel_instructor_registration_uses_same_schema_without_extra_call(monkeypatch):
    class RegistryError(RuntimeError):
        pass

    fake = client(response('{"pages":[1,4]}'))
    monkeypatch.setattr(fake, "_get_structured_client", Mock(side_effect=RegistryError("Mode not registered")))
    result, _, state = fake.structured_chat_completion_with_usage(
        messages=[{"role": "user", "content": "页码"}], response_model=pdf_reader.PageSelection,
        return_response_state=True)
    assert result.pages == [1, 4] and state["structured_output_mode"] == "json_schema_prompt"
    fake.completion_fn.assert_called_once()
    assert config.runtime_metrics().get("retries", 0) == 0


def test_account_for_rejected_json_before_retry(monkeypatch):
    monkeypatch.setattr(config.time, "sleep", lambda _: None)
    fake = client(response('{"pages":"429"}'), response('{"pages":[1]}'))
    fake.structured_chat_completion_with_usage(messages=[], response_model=pdf_reader.PageSelection,
                                                json_schema_prompt=True)
    assert config.runtime_metrics()["total_tokens"] == 34
    assert not config._COOLDOWNS


@pytest.mark.parametrize("setting,expected", [
    (None, 65536), ("", 65536), ("bad", 65536), ("0", 65536), ("393217", 65536),
    ("32768", 32768), ("393216", 393216),
])
def test_long_report_token_limit(monkeypatch, setting, expected):
    if setting is None:
        monkeypatch.delenv("ANALYSIS_MAX_TOKENS", raising=False)
    else:
        monkeypatch.setenv("ANALYSIS_MAX_TOKENS", setting)
    assert config._get_analysis_max_tokens() == expected


@pytest.mark.parametrize("mode", ["text", "image", "markdown"])
@pytest.mark.parametrize("finish", ["stop", "length", "max_tokens"])
def test_final_report_limit_and_no_retry_on_truncation(monkeypatch, mode, finish):
    # 在 SDK 边界检查实际参数。截断时不能让 JSON 重试或 Markdown 回退重复发送整篇论文。
    monkeypatch.setattr(config, "ANALYSIS_MAX_TOKENS", 65536)
    blocks = analyzer.StructuredPaperAnalysis(
        chinese_title="误差分析", research_background="背景", main_results="定理",
        methods_and_tools="方法", comparison_with_previous_work="比较")
    text = analyzer.render_structured_analysis_markdown(blocks)
    content = text if mode == "markdown" else blocks.model_dump_json()
    fake = client(response(content if finish == "stop" else content[:15], finish=finish))
    if mode == "markdown":
        fake.structured_chat_completion_with_usage = Mock(side_effect=ValueError("invalid format"))
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: fake)
    materials = [pdf_reader.Material(1, "实验", b"png")] if mode == "image" else []
    args = ("论文", materials, None, "标题", False, fake.get_analysis_request_config(False), False)
    if finish == "stop":
        assert analyzer.valid_analysis(analyzer._request_report(*args)[0])
    else:
        with pytest.raises(config.AIOutputTruncated):
            analyzer._request_report(*args)
    fake.completion_fn.assert_called_once()
    sent = fake.completion_fn.call_args.kwargs
    assert sent["max_tokens"] == 65536 and "long_report" not in sent
    assert sent["extra_body"]["thinking"]["type"] == "disabled"
    assert config.runtime_metrics()["responses"] == 1
    assert not config.runtime_metrics().get("retries")


def test_output_limit_only_for_deepseek_non_thinking_report(monkeypatch):
    monkeypatch.setattr(config, "ANALYSIS_MAX_TOKENS", 32768)
    fake = client(response(), response('{"pages":[1]}'), response(), response())
    fake.chat_completion([], long_report=True)
    fake.structured_chat_completion_with_usage([], pdf_reader.PageSelection, json_schema_prompt=True)
    fake.chat_completion([])
    fake.chat_completion([], thinking_mode=True, long_report=True)
    sent = [c.kwargs for c in fake.completion_fn.call_args_list]
    assert [c.get("max_tokens") for c in sent] == [32768, None, None, None]
    assert sent[-1]["extra_body"]["thinking"]["type"] == "enabled"
    monkeypatch.setitem(config.PROVIDER_CONFIG["qwen"], "api_key", "offline-test")
    other = config.AIClient("qwen", "qwen-test")
    other.completion_fn = Mock(return_value=response())
    other.chat_completion([], long_report=True)
    assert "max_tokens" not in other.completion_fn.call_args.kwargs
