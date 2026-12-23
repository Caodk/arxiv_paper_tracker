"""真实生成微型 PDF 验证页数、缓存和原文件保护，AI 只使用测试替身。"""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import requests
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import analyzer
import cache
import utils


def pdf(path, content="boundary data"):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40, 60), content)
        doc.new_page()
        doc.new_page().insert_text((40, 60), "last theorem")
        doc.save(path)


@pytest.fixture
def client(tmp_path, monkeypatch):
    settings = dict(provider="deepseek", effective_model="mock", structured_mode="json",
                    thinking_requested=False, thinking_applied=False)
    fake = Mock()
    fake.get_analysis_request_config.return_value = settings
    blocks = analyzer.StructuredPaperAnalysis(
        chinese_title="边界值问题", research_background="模型", main_results="误差界",
        methods_and_tools="有限元", comparison_with_previous_work="比较",
    )
    fake.structured_chat_completion_with_usage.return_value = (
        blocks, {}, {**settings, "structured_output_mode": "json"})
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: fake)
    monkeypatch.setattr(analyzer, "get_analysis_cleanup_request_config",
                        lambda: {"cleanup_requested": False, "cleanup_applied": False})
    monkeypatch.setattr(analyzer, "_estimate_message_tokens", lambda *a, **k: 500)
    return fake


def test_local_pdf_title_pages_cache_and_changed_contents(tmp_path, client):
    path = tmp_path / "my-local.pdf"
    pdf(path)
    raw = path.read_bytes()
    _, _, meta = analyzer.analyze_pdf_only(path, max_pages=1, include_prompt_estimate=True)
    first = client.structured_chat_completion_with_usage.call_args.kwargs["messages"][1]["content"]
    assert "my local" in first and "last theorem" not in first
    assert meta["pdf_text_pages"] == 1 and meta["pdf_page_numbers"] == [1]
    _, _, cached = analyzer.analyze_pdf_only(path, max_pages=1, include_prompt_estimate=True)
    assert cached["from_cache"] and client.structured_chat_completion_with_usage.call_count == 1
    _, _, full = analyzer.analyze_pdf_only(path, max_pages=None, include_prompt_estimate=True)
    assert "last theorem" in client.structured_chat_completion_with_usage.call_args.kwargs["messages"][1]["content"]
    assert full["pdf_page_numbers"] == [1, 3] and "1、3" in analyzer.pdf_scope(full)
    assert client.structured_chat_completion_with_usage.call_count == 2
    assert raw == path.read_bytes()
    pdf(tmp_path / "replacement.pdf", "new data")
    (tmp_path / "replacement.pdf").replace(path)
    analyzer.analyze_pdf_only(path, max_pages=1)
    assert client.structured_chat_completion_with_usage.call_count == 3


def test_invalid_and_empty_text_skip_model(tmp_path, client):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"<html>rate limited</html>")
    result, _, _ = analyzer.analyze_pdf_only(path)
    assert not analyzer.valid_analysis(result)
    empty = tmp_path / "blank.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(empty)
    assert not analyzer.valid_analysis(analyzer.analyze_pdf_only(empty)[0])
    client.structured_chat_completion_with_usage.assert_not_called()


def test_only_own_download_is_cleaned(tmp_path, monkeypatch):
    monkeypatch.setattr(utils.time, "sleep", lambda _: None)
    folder = tmp_path / "papers"
    folder.mkdir()
    local = folder / "2612.12345.pdf"
    local.write_bytes(b"user file")
    good = tmp_path / "paper.pdf"
    pdf(good)
    paper = SimpleNamespace(title="PDE", get_short_id=lambda: "2612.12345",
                            download_pdf=lambda name: Path(name).write_bytes(good.read_bytes()))
    downloaded = utils.download_paper(paper, folder)
    assert downloaded != local and downloaded.read_bytes() == good.read_bytes()
    utils.delete_pdf(local)
    utils.delete_pdf(downloaded)
    assert local.read_bytes() == b"user file" and not downloaded.exists()
    paper.download_pdf = lambda name: Path(name).write_bytes(b"HTTP error")
    assert utils.download_paper(paper, folder) is None
    assert list(folder.iterdir()) == [local]


def test_request_and_response_keys_agree_when_cleanup_is_on():
    req = dict(provider="qwen", effective_model="test", structured_mode="json",
               cleanup_requested=True, cleanup_applied=False, cleanup_provider="qwen",
               cleanup_effective_model="editor", max_pages=15)
    resp = {**req, "structured_output_mode": "json", "cleanup_attempted": True, "cleanup_applied": True}
    key = cache.build_analysis_cache_key("1v1", req)
    assert key == cache.build_analysis_cache_key("1v1", resp)
    for change in ({"max_pages": None}, {"thinking_applied": True}, {"effective_model": "x"},
                   {"cleanup_requested": False}, {"analysis_schema_version": "other"}):
        assert key != cache.build_analysis_cache_key("1v1", {**req, **change})

def test_missing_pdf_has_no_second_retry_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(utils.time, "sleep", lambda n: pytest.fail("404 不能继续重试"))
    paper = SimpleNamespace(title="PDE", download_pdf=Mock(side_effect=requests.HTTPError("404")))
    assert utils.download_paper(paper, tmp_path) is None
    paper.download_pdf.assert_called_once()
    assert not list(tmp_path.iterdir())

def test_resume_only_failed_translation_without_pdf_or_another_analysis(tmp_path, client, monkeypatch):
    import shutil
    import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cache, "CACHE_DIR", Path(".tracker-state/ai-cache"))
    monkeypatch.setattr(main.time, "sleep", lambda _: None)
    paper = SimpleNamespace(title="PDE", summary="Boundary value problem", authors=[],
                            categories=["math.NA"], published="2026-12-11",
                            get_short_id=lambda: "2612.12345v1", forced_reading_level="A", forced_authors=["A. First"])
    original = tmp_path / "paper.pdf"
    pdf(original)
    download = Mock(return_value=original)
    monkeypatch.setattr(main, "download_paper", download)
    translations = Mock(side_effect=["**翻译出错**: 429", "**中文标题**: 测试\n\n**摘要翻译**: 边界条件"])
    monkeypatch.setattr(main, "translate_abstract_with_deepseek", translations)
    client.structured_chat_completion_with_usage.return_value[2]["fallback_reason"] = "private_test"
    assert main.process_single_paper_task(paper, 1, 1) == (-1, None)
    cached = next(cache.CACHE_DIR.glob("analysis_*.json"))
    assert "private_test" not in cached.read_text(encoding="utf-8")
    # 新 runner 只能访问工件，不应再向 arXiv 下载同一版本。
    shutil.copytree(".tracker-state", "resume/.tracker-state")
    monkeypatch.chdir("resume")
    result = main.process_single_paper_task(paper, 1, 1)
    assert main.usable_result(result) and result[0] == 1 and result[1][3]["from_cache"]
    assert translations.call_count == 2
    download.assert_called_once()
    client.structured_chat_completion_with_usage.assert_called_once()
    assert analyzer.cached_paper_analysis(paper, 30, None) is None
