"""普通日报的端到端离线测试。在两个隔离工作目录里仅传递已保存的进度。"""
import datetime as dt
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import analyzer
import announcements as ann
import arxiv_http
import author_store
import cache
import emailer
import main
from run_state import DailyProgress
import utils

DATE = "2026-12-22"
FULL = "**中文标题**: 测试\n\n**摘要翻译**: 方法与误差。"
TITLE = "**中文标题**: 标题"
ANALYSIS = analyzer.render_structured_analysis_markdown(analyzer.StructuredPaperAnalysis(
    chinese_title="论文", research_background="波动方程", main_results="误差估计",
    methods_and_tools="有限元", comparison_with_previous_work="同类方法",
))


def batch():
    names = ["A. First", "B. Second", "C. Third"]
    ids = [f"2612.3000{i}" for i in range(3)]
    entries = [SimpleNamespace(id=f"https://arxiv.org/abs/{uid}v1", authors=[SimpleNamespace(name=name)],
                              published="2026-11-12T18:00:00Z", tags=[SimpleNamespace(term="math.NA")],
                              title=uid, summary="PDE") for uid, name in zip(ids, names)]
    listing = {"ids": ids, "expected": len(ids), "date": DATE, "sha256": ann._digest(ids),
               "counts": {"math.NA": 3}, "sources": {uid: ["math.NA"] for uid in ids}}
    return ann.AnnouncementPapers(listing, entries)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "configure_logging", lambda: None)
    monkeypatch.setattr(main, "get_recent_papers", lambda *a, **kw: batch())
    monkeypatch.setattr(main, "MAX_THREADS", 2)
    monkeypatch.setattr(main.time, "sleep", lambda n: None)
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(analyzer, "get_cached_classification", lambda key: (0, "无关"))
    watch = tmp_path / "authors.json"
    watch.write_text(json.dumps([{"name": "A. First", "force_priority_1": True},
                                 {"name": "B. Second", "notes": "PRIVATE"}]))
    monkeypatch.setattr(author_store, "TRACKED_PATH", watch)
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: pytest.fail("不能连接模型"))
    monkeypatch.setattr(utils, "translate_abstract_with_deepseek", lambda *a, **kw: pytest.fail("渲染不能调用模型"))
    monkeypatch.setattr(main, "cached_paper_analysis", lambda *args: None)
    monkeypatch.setattr(main, "download_paper", Mock(return_value=Path("original.pdf")))
    monkeypatch.setattr(main, "analyze_paper", Mock(return_value=(ANALYSIS, {}, {"pdf_page_numbers": [1, 2, 5]})))
    monkeypatch.setattr(main, "translate_abstract_with_deepseek", Mock(
        side_effect=lambda p, translate_title_only=False: TITLE if translate_title_only else FULL))
    monkeypatch.setattr(main, "send_email", Mock(return_value=True))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "outputs"))
    monkeypatch.setattr(sys, "argv", ["main.py", "--announcement-date", DATE, "-p", "all"])
    Path("original.pdf").write_bytes(b"untouched")
    return tmp_path


def test_interrupted_resume_dedup_and_delivery(setup, monkeypatch):
    main.translate_abstract_with_deepseek.side_effect = (
        lambda p, **kw: "**翻译出错**: 429" if p.title.endswith("1") else TITLE if kw else FULL)
    assert main.main() == 1
    assert not main.send_email.called and not Path("outputs").exists()
    assert "partial_run: True" in Path("results/arxiv_analysis_checkpoint.md").read_text(encoding="utf-8")
    assert not Path(f"results/arxiv_analysis_{DATE}.md").exists()
    assert main.analyze_paper.call_args.kwargs["max_pages"] is None
    assert Path("original.pdf").read_bytes() == b"untouched"

    # 模拟 GitHub Actions 新 runner，只有进度工件从上一轮传过来。
    next_run = setup / "next"
    shutil.copytree(".tracker-state", next_run / ".tracker-state")
    monkeypatch.chdir(next_run)
    monkeypatch.setattr(main, "translate_abstract_with_deepseek", Mock(return_value=FULL))
    main.main()
    assert main.translate_abstract_with_deepseek.call_count == 1
    assert main.analyze_paper.call_count == main.download_paper.call_count == 1
    main.send_email.assert_called_once()
    mail = main.send_email.call_args.args[0]
    assert DATE in mail and "A. First（强制一级）" in mail and "B. Second" in mail
    output = Path(f"results/arxiv_analysis_{DATE}.md")
    report = output.read_text(encoding="utf-8")
    assert "partial_run: False" in report and "PRIVATE" not in report
    assert f"report_date: {DATE}" in report and "首次投稿日**: 2026-11-12" in report
    assert "A. First（强制一级）" in report and "PDF 实读页**: 1–2、5" in report
    assert "⭐ 关注作者**: B. Second" in report
    assert ann.verify(report, batch().listing)
    assert (setup / "outputs").read_text().strip() == f"report={output.as_posix()}"
    main.main()
    assert output.read_text(encoding="utf-8") == report
    assert main.send_email.call_count == main.translate_abstract_with_deepseek.call_count == 1


def test_failure_retries_only_email_and_uncertain_state_blocks_repeat(setup):
    main.send_email.return_value = False
    assert main.main() == 1
    assert Path("outputs").exists()
    main.send_email.side_effect = emailer.DeliveryUnknown("unknown")
    with pytest.raises(emailer.DeliveryUnknown):
        main.main()
    with pytest.raises(RuntimeError, match="投递状态不明"):
        main.main()
    assert main.send_email.call_count == 2 and main.analyze_paper.call_count == 1


def test_list_only_cannot_spend_or_publish(setup, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--check-list"])
    assert main.main() == 0
    for mock in (main.download_paper, main.analyze_paper, main.translate_abstract_with_deepseek, main.send_email):
        mock.assert_not_called()
    assert not Path("outputs").exists()


def test_failed_download_does_not_downgrade_or_publish(setup):
    main.download_paper.return_value = None
    assert main.main() == 1
    assert main.translate_abstract_with_deepseek.call_count == 2
    assert not main.send_email.called and not Path("outputs").exists()


def test_equal_count_wrong_ids_never_publish(setup, monkeypatch):
    real_write = main.write_to_conclusion

    def corrupt(*args, **kwargs):
        f = real_write(*args, **kwargs)
        if f.name.endswith(".partial"):
            f.write_text(f.read_text(encoding="utf-8").replace("2612.30001", "2612.99999"), encoding="utf-8")
        return f

    monkeypatch.setattr(main, "write_to_conclusion", corrupt)
    with pytest.raises(ValueError, match="禁止发布"):
        main.main()
    assert not main.send_email.called and not Path("outputs").exists()


def test_resume_respects_page_count_and_author_rule_changes(setup):
    papers = batch()
    author_store.match_authors(papers)
    p = papers[0]
    p.abstract_translation = FULL
    original = DailyProgress(papers, 10, None)
    original.save((1, (p, ANALYSIS, None, {})))
    assert original.restore(p)[0] == 1
    assert DailyProgress(papers, None, None).restore(p) is None
    p.forced_authors = ()
    assert DailyProgress(papers, 10, None).restore(p) is None
    original._path(p).write_text("{", encoding="utf-8")
    assert original.restore(p) is None


def test_no_smtp_settings_is_optional_but_partial_is_an_error(monkeypatch):
    for key in ("SMTP_SERVER", "SMTP_PASSWORD", "SMTP_USERNAME", "EMAIL_TO", "EMAIL_FROM"):
        monkeypatch.setattr(emailer, key, None)
    assert emailer.send_email("skip") is None
    monkeypatch.setattr(emailer, "SMTP_SERVER", "example.invalid")
    assert emailer.send_email("incomplete") is False
