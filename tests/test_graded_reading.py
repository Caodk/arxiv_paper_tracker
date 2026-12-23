"""真实 PDF 提取配合离线模型，验证分级、图表和断点。"""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import analyzer
import cache
import config
import pdf_reader as reader


def make_pdf(path, count=16):
    # 第 11 页以后才有实验，避免“前十页”碰巧通过测试。
    with pymupdf.open() as doc:
        for n in range(1, count + 1):
            page = doc.new_page(width=460, height=620)
            label = {
                1: "1. Introduction", 3: "2. Discretization", 5: "Theorem 2.1 (Main error estimate)",
                11: "4. Numerical experiments", 12: "Table 1. Mesh convergence",
                14: "5. Conclusion", 15: "References", 16: "Appendix A. Numerical results",
            }.get(n, "Background discussion")
            page.insert_text((50, 46), label, fontsize=14)
            page.insert_text((50, 74), f"Input material page-{n:02d}. Details of the proof follow here.")
            if n == 12:
                for x in (60, 160, 260, 360):
                    page.draw_line((x, 100), (x, 220))
                for y in (100, 130, 160, 190, 220):
                    page.draw_line((60, y), (360, y))
                for i, row in enumerate([("h", "Error", "Order"), ("1/4", "0.25", "-"),
                                         ("1/8", "0.0625", "2.0"), ("1/16", "0.015625", "2.0")]):
                    for j, value in enumerate(row):
                        page.insert_text((70 + 100 * j, 120 + i * 30), value)
            elif n == 13:
                page.insert_text((66, 170), "Error")
                page.insert_text((315, 185), "o FEM    x LOD")
                page.draw_line((80, 180), (80, 345))
                page.draw_line((80, 345), (394, 345))
                page.draw_polyline([(83, 183), (230, 245), (382, 311)], color=(0, 0.4, 0.8), width=2)
                page.draw_polyline([(83, 201), (230, 269), (382, 337)], color=(0.8, 0.2, 0), width=2)
                page.insert_text((195, 364), "Degrees of freedom")
                page.insert_text((60, 394), "Figure 3. Convergence of the two methods.")
        doc.save(path)
    return path


@pytest.fixture
def paper():
    return SimpleNamespace(title="Multiscale finite elements", summary="A PDE solver.", authors=[],
                           categories=["math.NA"], published="2026-12-22", reading_level="B",
                           get_short_id=lambda: "2612.10001v1")


def result():
    return analyzer.StructuredPaperAnalysis(
        chinese_title="多尺度有限元", research_background="研究椭圆问题。",
        main_results=r"误差满足 $O(h^2)$。", methods_and_tools="改变试探空间。",
        comparison_with_previous_work="同一网格下与经典有限元对比。",
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    config.start_runtime()
    settings = dict(provider="deepseek", effective_model="test", structured_mode="json",
                    thinking_requested=False, thinking_applied=False)
    fake = Mock()
    fake.get_analysis_request_config.return_value = settings

    def structured(**options):
        if options["response_model"] is reader.PageSelection:
            # 故意只要证明页，确保本地补入后半篇图表，同时丢弃越界页码。
            return reader.PageSelection(pages=[0, 8, 8, 99], figure_pages=[12, 13, 99]), {}
        assert options["response_model"] is analyzer.StructuredPaperAnalysis
        return result(), {"total_tokens": 10}, {**settings, "effective_model": "actual-alias"}

    fake.structured_chat_completion_with_usage.side_effect = structured
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "ai-cache")
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: fake)
    monkeypatch.setattr(analyzer, "get_analysis_cleanup_request_config", lambda: {"cleanup_requested": False})
    return fake


def test_selection_keeps_late_experiments_table_and_figure_once(tmp_path, client, paper):
    sample = make_pdf(tmp_path / "paper.pdf")
    analysis, usage, meta = analyzer.analyze_paper(sample, paper, max_pages="auto")
    assert analyzer.valid_analysis(analysis) and usage["total_tokens"] == 10
    assert meta["reading_level"] == "B" and meta["pdf_total_pages"] == 16
    assert meta["experiment_pages"] == [11, 12, 13, 16]
    assert meta["page_plan"] == [1, 3, 4, 5, 6, 8, 11, 12, 13, 14, 16]
    assert meta["image_pages"] == [13] and meta["table_count"] == meta["text_tables"] == 1
    assert "一级 B" in analyzer.pdf_scope(meta) and "图像页 13" in analyzer.pdf_scope(meta)
    calls = client.structured_chat_completion_with_usage.call_args_list
    assert len(calls) == 2
    assert "页面索引" in calls[0].kwargs["messages"][-1]["content"]
    blocks = calls[1].kwargs["messages"][-1]["content"]
    assert calls[1].kwargs["json_schema_prompt"] is True
    assert [b["type"] for b in blocks] == ["text", "text", "image_url"]
    text = blocks[0]["text"]
    assert "page-16" in text and "page-07" not in text
    assert "1/16\t0.015625\t2.0" in text and text.count("0.015625") == 1
    assert "第 13 页" in blocks[1]["text"]
    assert blocks[2]["image_url"]["url"].startswith("data:image/png;base64,iVBOR")
    assert all("data:image" not in f.read_text(encoding="utf-8") for f in cache.CACHE_DIR.glob("*.json"))
    # 结果在渲染和 API 返回真实模型名之后仍可通过原请求找回。
    cached, cost, cached_meta = analyzer.cached_paper_analysis(paper, "auto", None)
    assert cached == analysis and not cost and cached_meta["from_cache"]
    assert cached_meta["effective_model"] == "actual-alias"
    assert len(calls) == 2
    paper.reading_level = "A"
    assert analyzer.cached_paper_analysis(paper, "auto", None) is None
    assert analyzer.cached_paper_analysis(paper, 10, None) is None


@pytest.mark.parametrize("level,limit,expected", [("A", "auto", 16), ("C", "auto", 10), ("B", 3, 3), ("C", None, 16)])
def test_full_first_ten_and_explicit_overrides(tmp_path, client, paper, level, limit, expected):
    paper.reading_level = level
    _, _, meta = analyzer.analyze_paper(make_pdf(tmp_path / "input.pdf"), paper, max_pages=limit)
    assert meta["pdf_page_numbers"] == list(range(1, expected + 1))
    assert meta["reading_level"] == (level if limit == "auto" else None)
    assert meta.get("image_pages", []) == ([13] if level == "A" else [])
    only_call = client.structured_chat_completion_with_usage
    only_call.assert_called_once()
    text = str(only_call.call_args.kwargs["messages"][-1]["content"])
    assert ("page-11" in text) == (expected > 10)
    assert ("不推断未读页" in text) == (limit == "auto" and level == "C")


def test_short_b_does_not_pay_for_selection(tmp_path, client, paper):
    path = make_pdf(tmp_path / "first.pdf", count=1)
    _, _, meta = analyzer.analyze_paper(path, paper, max_pages="auto")
    assert meta["page_plan"] == [1] and "覆盖全文" in meta["reading_method"]
    assert config.runtime_metrics()["selection_saved"] == 1
    client.structured_chat_completion_with_usage.assert_called_once()


def test_failed_selection_and_local_safeguards(paper, client):
    pages = reader._annotate([reader.Page(1, "Introduction"), reader.Page(2, "An explanation"),
                              reader.Page(3, "Main statement"), reader.Page(4, "Closing remarks")])
    client.structured_chat_completion_with_usage.side_effect = ValueError("Invalid format")
    assert reader.choose_pages(pages, "B", paper, client, "k", False)[0] == [1, 2, 3, 4]
    client.structured_chat_completion_with_usage.side_effect = config.AITransientError("cooldown")
    with pytest.raises(config.AITransientError):
        reader.choose_pages(pages, "B", paper, client, "k", False)
    pages = reader._annotate([reader.Page(i, t) for i, t in enumerate([
        "Introduction", "Proof text", "2. Method", "Theorem 2.1", "Background", "5. Numerical experiments",
        "Table 4. Error", "Table 4 (continued)", "Conclusion", "References",
    ], 1)])
    assert {6, 7, 8, 9} <= reader.essential_pages(pages)
    assert pages[7].continued and not pages[9].experiment
    client.structured_chat_completion_with_usage.side_effect = None
    client.structured_chat_completion_with_usage.return_value = reader.PageSelection(pages=[], full_text=True), {}
    assert reader.choose_pages(pages, "B", paper, client, "k", False)[0] == list(range(1, 11))


def test_selection_cached_after_failed_report_and_no_image_loss(tmp_path, client, paper):
    path = make_pdf(tmp_path / "chart.pdf")
    request = client.structured_chat_completion_with_usage
    original = request.side_effect
    request.side_effect = [(reader.PageSelection(pages=[8]), {}), config.AIImageUnsupported()]
    failed = analyzer.analyze_paper(path, paper, max_pages="auto")
    assert not analyzer.valid_analysis(failed[0])
    assert analyzer.cached_paper_analysis(paper, "auto", None) is None
    client.chat_completion_with_usage.assert_not_called()
    request.side_effect = original
    assert analyzer.analyze_paper(path, paper, max_pages="auto")[2]["image_pages"] == [13]
    assert request.call_count == 3


def test_optional_image_failure_is_visible(tmp_path, client, paper, monkeypatch):
    sample = make_pdf(tmp_path / "paper.pdf", 2)
    paper.reading_level = "A"
    monkeypatch.setattr(reader, "inspect_pdf", lambda path: [
        reader.Page(1, "Illustration", figure_count=1), reader.Page(2, "methods")])
    request = client.structured_chat_completion_with_usage
    request.side_effect = [config.AIImageUnsupported(), (result(), {}, {})]
    _, _, meta = analyzer.analyze_paper(sample, paper, max_pages="auto")
    assert meta["skipped_images"] == [1] and not meta["image_pages"]
    assert "未读取图像页 1" in analyzer.pdf_scope(meta)
    assert "未能读取的图像页 [1]" in request.call_args.kwargs["messages"][-1]["content"]


def test_long_article_reuses_successful_evidence(tmp_path, client, paper):
    paper.reading_level = "A"
    sample = make_pdf(tmp_path / "long.pdf", count=6)
    request = client.structured_chat_completion_with_usage
    request.side_effect = [config.AIInputTooLarge(), (result(), {"total_tokens": 10}, {})]
    notes = client.chat_completion_with_usage
    notes.side_effect = [("第一段证据", {"total_tokens": 6}), config.AITransientError("cooldown"),
                         ("第二段证据", {"total_tokens": 7})]
    with pytest.raises(config.AITransientError):
        analyzer.analyze_paper(sample, paper, max_pages="auto")
    analysis, cost, meta = analyzer.analyze_paper(sample, paper, max_pages="auto")
    assert analyzer.valid_analysis(analysis) and meta["segmented"]
    assert cost == {"total_tokens": 17}
    assert request.call_count == 2 and notes.call_count == 3
    combined = request.call_args.kwargs["messages"][-1]["content"]
    assert "第一段证据" in combined and "第二段证据" in combined
    assert "page-01" in str(notes.call_args_list[0]) and "page-04" in str(notes.call_args_list[2])
    assert "page-01" not in str(notes.call_args_list[2])


def test_markdown_fallback_keeps_image_and_cannot_pass_empty_sections(tmp_path, client, paper):
    sample = make_pdf(tmp_path / "article.pdf")
    paper.reading_level = "A"
    client.structured_chat_completion_with_usage.side_effect = ValueError("invalid JSON")
    client.chat_completion_with_usage.return_value = analyzer.render_structured_analysis_markdown(result()), {}, {}
    translated, _, meta = analyzer.analyze_paper(sample, paper, max_pages="auto")
    assert analyzer.valid_analysis(translated) and meta["structured_output_fallback"]
    cached = analyzer.cached_paper_analysis(paper, "auto", None)
    assert cached[0] == translated and cached[2]["structured_output_fallback"]
    assert not analyzer.valid_reading_meta({**meta, "page_plan": [1, 2]}, "A")
    assert not analyzer.valid_reading_meta({**meta, "image_pages": [99]}, "A")
    assert client.chat_completion_with_usage.call_args.kwargs["messages"][-1]["content"][-1]["type"] == "image_url"
    assert not analyzer.valid_analysis(translated.replace("研究椭圆问题。", ""))
    assert analyzer.valid_analysis(translated.replace("研究椭圆问题。", r"$$\nabla u \times \theta$$"))
    assert not analyzer.valid_analysis(translated + "\n$$\nX")


def test_three_rule_tables_are_only_replaced_on_exact_match(tmp_path):
    path = tmp_path / "booktabs.pdf"
    with pymupdf.open() as doc:
        for ambiguous in (False, True):
            page = doc.new_page()
            page.insert_text((40, 52), "6. Numerical results")
            page.insert_text((40, 75), "Table 4. Comparison of methods")
            for y in (90, 112, 172):
                page.draw_line((40, y), (256, y))
            for i, row in enumerate([("h", "FEM", "LOD"), ("1/8", "0.2", "0.1"),
                                     ("1/16", "0.1", "0.05"), ("1/32", "0.05", "0.025")]):
                for j, field in enumerate(row):
                    if ambiguous and i == 2 and j == 1:
                        continue
                    page.insert_text((50 + 70 * j, 104 + 20 * i), field)
        doc.save(path)
    pages = reader.inspect_pdf(path)
    assert len(pages[0].tables) == 1 and not pages[0].needs_image
    assert not pages[1].tables and pages[1].needs_image
    material, _ = reader.read_material(path, pages, [1, 2], set())
    assert material[0].text.count("0.025") == 1 and not material[0].image
    assert material[1].image and material[1].critical


def test_scan_included_even_if_selection_misses_it(tmp_path, client, paper):
    path = tmp_path / "scan.pdf"
    with pymupdf.open() as doc:
        source = doc.new_page(width=300, height=260)
        source.insert_text((40, 100), "A result on an image-only page.")
        png = source.get_pixmap().tobytes("png")
        middle = doc.new_page(width=300, height=260)
        middle.insert_text((30, 100), "Auxiliary material")
        scan = doc.new_page(width=300, height=260)
        scan.insert_image(scan.rect, stream=png)
        doc.save(path)
    _, _, meta = analyzer.analyze_paper(path, paper, max_pages="auto")
    assert meta["image_pages"] == [3] and 3 not in meta["pdf_page_numbers"]
    assert 3 in meta["page_plan"]


@pytest.mark.parametrize("manual", [False, True])
def test_announcement_grade_order_and_idempotent_resume(tmp_path, monkeypatch, client, manual):
    import json
    import announcements as ann
    import author_store
    import main
    import run_state
    import translator

    monkeypatch.chdir(tmp_path)
    sample = make_pdf(tmp_path / "local.pdf")
    authors = tmp_path / "authors.json"
    authors.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(author_store, "TRACKED_PATH", authors)
    monkeypatch.setattr(main, "configure_logging", lambda: None)
    monkeypatch.setattr(main.time, "sleep", lambda duration: None)
    monkeypatch.setattr(main, "download_paper", Mock(return_value=sample))
    monkeypatch.setattr(main, "send_email", lambda *a, **kw: pytest.fail("不得发邮件"))
    monkeypatch.setattr(analyzer, "_estimate_message_tokens", lambda *args, **kw: 42)
    monkeypatch.delenv("TRACKER_SLOT", raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    day = "2026-12-22"
    ids = [f"2612.1010{i}" for i in range(5)]
    entries = [SimpleNamespace(id=f"https://arxiv.org/abs/{uid}v1", authors=[],
                               published="2026-11-12T18:00:00Z", tags=[SimpleNamespace(term="math.NA")],
                               title=f"Paper {letter}", summary="A method.") for uid, letter in zip(ids, "CBATS")]
    listing = {"ids": ids, "expected": len(ids), "date": day, "sha256": ann._digest(ids),
               "counts": {"math.NA": 5}, "sources": {uid: ["math.NA"] for uid in ids}}
    monkeypatch.setattr(main, "get_recent_papers", lambda *a, **kw: ann.AnnouncementPapers(listing, entries))

    def classify(p):
        letter = p.title[-1]
        if letter in "ABC":
            p.reading_level = letter
            return 1, "数值离散"
        return (2, "一般方向") if letter == "S" else (0, "无关")

    def translate(p, translate_title_only=False):
        title = f"**中文标题**: 文章 {p.title[-1]}"
        return title if translate_title_only else title + "\n\n**摘要翻译**: 一种方法。"

    monkeypatch.setattr(main, "check_topic_relevance", Mock(side_effect=classify))
    monkeypatch.setattr(main, "translate_abstract_with_deepseek", Mock(side_effect=translate))
    monkeypatch.setattr(translator, "get_ai_client", lambda: pytest.fail("渲染不应调用模型"))
    args = ["main.py", "--announcement-date", day, "--no-email"] + (["-p", "2"] if manual else [])
    monkeypatch.setattr(sys, "argv", args)
    assert not main.main()
    file = tmp_path / "results" / f"arxiv_analysis_{day}.md"
    first = file.read_text(encoding="utf-8")
    assert run_state.verify_report(first, listing)
    assert main.download_paper.call_count == 3 and sample.exists()
    assert main.translate_abstract_with_deepseek.call_count == 5
    if manual:
        assert first.count("请求前 2 页") == 3
        assert "一级 A" not in first
    else:
        assert first.index("一级 A") < first.index("一级 B") < first.index("一级 C")
        assert first.count("图像页 13") == 2
    assert first.count("文章 S") == 1 and "文章 T" in first
    assert not main.main()
    stats = json.loads((tmp_path / ".tracker-state/days" / day / "status.json").read_text(encoding="utf-8"))
    assert stats["reading_stats"]["restored"] == 5
    assert file.read_text(encoding="utf-8") == first
    assert main.check_topic_relevance.call_count == 5 and main.download_paper.call_count == 3
    assert main.translate_abstract_with_deepseek.call_count == 5


def test_email_uses_validated_translation_and_keeps_formulas(monkeypatch):
    from datetime import datetime
    import emailer

    math = r"$a^{**}<\theta$"
    paper = SimpleNamespace(title="Test", authors=[], categories=["math.NA"], published=datetime(2026, 11, 1),
                            entry_id="https://arxiv.org/abs/2612.01001v1",
                            abstract_translation=f"**中文标题**: 校验后标题\n\n**摘要翻译**: 公式 {math}")
    report = analyzer.render_structured_analysis_markdown(result())
    body = emailer.format_email_content([(paper, report, {})], [], [])
    assert "校验后标题" in body and "多尺度有限元" not in body
    assert body.count("**摘要翻译**") == 1
    for key in ("SMTP_SERVER", "SMTP_PASSWORD", "SMTP_USERNAME", "EMAIL_FROM"):
        monkeypatch.setattr(emailer, key, "offline")
    monkeypatch.setattr(emailer, "EMAIL_TO", ["test@example.invalid"])
    monkeypatch.setattr(emailer, "SMTP_PORT", 587)
    monkeypatch.setattr(emailer, "deliver", Mock())
    assert emailer.send_email(body)
    mime = emailer.deliver.call_args.args[0]
    html = next(part for part in mime.walk() if part.get_content_type() == "text/html")
    html = html.get_payload(decode=True).decode("utf-8")
    assert r"$a^{**}&lt;\theta$" in html and "ARXIVEMAILMATH" not in html
    assert "<h3>1. 校验后标题</h3>" in html and "<h2>4. 与经典方法的比较及数值实验</h2>" in html
