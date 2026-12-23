"""跨时段回放。所有公告、模型、博客和 SMTP 均为隔离的本地测试数据。"""
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
import arxiv_http
import author_store
import config
import daily_alert
from daily_status import DailyStatus, receipt
import main
from tests.test_math_announcements import feed, listing

DAY = "2026-12-22"
FILE = f"arxiv_analysis_{DAY}.md"
BLOG = Path("report_target/content/arxivanalysis") / FILE
DAYS = Path(".tracker-state/days") / DAY
IDS = ["2612.31001", "2612.31002", "2612.31003"]


def issue():
    return DailyStatus(DAY)


def mock_fetch(params, url=None, **kw):
    if url:
        return SimpleNamespace(content=listing(IDS[:2] if "math.NA" in url else IDS[1:]))
    return SimpleNamespace(content=feed(params["id_list"].split(",")))


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key, val in dict(TRACKER_SLOT="noon", TRACKER_HISTORY="NOT_STARTED", TRACKER_MAIL="true",
                         GITHUB_OUTPUT=str(tmp_path / "out"), GITHUB_RUN_ID="101", GITHUB_RUN_ATTEMPT="1",
                         GITHUB_REPOSITORY="owner/tracker", GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
                         PREP_OUTCOME="success", TARGET_OUTCOME="success", INSTALL_OUTCOME="success",
                         VALIDATION_OUTCOME="success", PUBLISH_OUTCOME="skipped",
                         REPORT_TARGET_REPOSITORY="owner/blog", REPORT_TARGET_PATH="content/arxivanalysis",
                         ARXIV_CATEGORIES="math.NA,math.AP", EMAIL_FROM="from@example.invalid",
                         EMAIL_TO="to@example.invalid", SMTP_SERVER="example.invalid", SMTP_PORT="587",
                         SMTP_USERNAME="test", SMTP_PASSWORD="unshared").items():
        monkeypatch.setenv(key, val)
    BLOG.parent.mkdir(parents=True)
    watch = tmp_path / "tracked.json"
    watch.write_text("[]")
    monkeypatch.setattr(author_store, "TRACKED_PATH", watch)
    monkeypatch.setattr(main, "configure_logging", lambda: None)
    monkeypatch.setattr(main, "MAX_THREADS", 1)
    monkeypatch.setattr(main, "CATEGORIES", ["math.NA", "math.AP"])
    monkeypatch.setattr(main.time, "sleep", lambda *a: None)
    monkeypatch.setattr(arxiv_http, "STATE", Path(".tracker-state"))
    worker = Mock(side_effect=lambda p, *a: (0, (p, "无关", "**中文标题**: 测试")))
    monkeypatch.setattr(main, "process_single_paper_task", worker)
    monkeypatch.setattr(main, "send_email", Mock(return_value=True))
    monkeypatch.setattr(daily_alert, "deliver", Mock())
    monkeypatch.setattr(arxiv_http, "request", Mock(side_effect=mock_fetch))
    monkeypatch.setattr(sys, "argv", ["main.py", "--announcement-date", DAY])
    assert not issue().preflight()
    return worker


def publish(monkeypatch):
    shutil.copyfile(Path("results") / FILE, BLOG)
    monkeypatch.setenv("PUBLISH_OUTCOME", "success")
    return daily_alert.finish(issue())


def no_external_services():
    arxiv_http.request.side_effect = AssertionError("不得访问 arXiv")
    main.process_single_paper_task.side_effect = AssertionError("不能重新分析")


def test_missed_run_checks_two_lists_and_finished_recovery_is_free(run, monkeypatch):
    assert not main.main() and issue().data["status"] == "REPORT_READY"
    assert arxiv_http.request.call_count == 3 and run.call_count == 3
    assert issue().data["categories"] == {"math.NA": 2, "math.AP": 2}
    assert issue().data["expected_papers"] == issue().data["analyzed_papers"] == 3
    assert issue().data["primary_run"] == "NOT_STARTED"
    assert publish(monkeypatch) == 0 and issue().data["status"] == "COMPLETE"
    no_external_services()
    for slot in ("evening", "midnight", "final"):
        monkeypatch.setenv("TRACKER_SLOT", slot)
        assert issue().preflight()
        assert daily_alert.finish(issue()) == 0
    assert run.call_count == main.send_email.call_count * 3 == 3
    daily_alert.deliver.assert_not_called()


def test_failed_push_or_missing_remote_only_republishes_saved_markdown(run, monkeypatch):
    assert not main.main()
    report = (Path("results") / FILE).read_bytes()
    monkeypatch.setenv("PUBLISH_OUTCOME", "failure")
    assert daily_alert.finish(issue()) == 1
    assert issue().data["blog_status"] == "failed" and issue().data["email_sent"]
    no_external_services()
    # 模拟丢失逐篇数据和结果目录，只有进度里的已校验成品可用。
    (Path("results") / FILE).unlink()
    shutil.rmtree(DAYS / "papers")
    assert not issue().preflight() and not main.main()
    assert (Path("results") / FILE).read_bytes() == report
    assert publish(monkeypatch) == 0
    BLOG.unlink()
    assert not issue().preflight() and not main.main()
    assert publish(monkeypatch) == 0
    main.send_email.assert_called_once()
    assert run.call_count == 3


def test_email_failure_can_publish_and_then_only_retry_mail(run, monkeypatch):
    main.send_email.return_value = False
    assert main.main() == 1
    assert publish(monkeypatch) == 1
    assert issue().data["blog_published"] and issue().data["email_status"] == "failed"
    no_external_services()
    main.send_email.return_value = True
    Path("out").write_text("")
    assert not issue().preflight() and not main.main()
    assert issue().data["status"] == "COMPLETE" and not Path("out").read_text()
    assert main.send_email.call_count == 2
    assert main.send_email.call_args_list[0].args == main.send_email.call_args_list[1].args


def test_blog_present_without_receipt_must_not_send_again(run, monkeypatch):
    main.main()
    assert publish(monkeypatch) == 0
    shutil.rmtree(DAYS)
    no_external_services()
    assert not issue().preflight()
    with pytest.raises(RuntimeError, match="状态不明"):
        main.main()
    assert receipt(DAYS / "email.json") == "unknown"
    assert issue().data["blog_published"] and issue().data["reason"] == "email_unknown"
    main.send_email.assert_called_once()


@pytest.mark.parametrize("old,new", [
    ("2612.31002", "2612.31999"), ("2612.31003", "2612.31002"),
    ("partial_run: False", "partial_run: True"), (f"report_date: {DAY}", "report_date: 2026-12-21"),
    ("completed_papers: 3", "completed_papers: 2"), ("skipped_papers: 0", "skipped_papers: 1"),
    ("运行状态", "已改内容"),
])
def test_existing_report_conflict_cannot_be_replaced(run, monkeypatch, old, new):
    main.main()
    assert publish(monkeypatch) == 0
    original = BLOG.read_text(encoding="utf-8")
    assert old in original
    changed = original.replace(old, new)
    BLOG.write_text(changed, encoding="utf-8")
    Path("out").write_text("")
    assert not issue().preflight()
    no_external_services()
    with pytest.raises(ValueError, match="冲突"):
        main.main()
    assert issue().data["status"] == "NEEDS_REVIEW"
    assert BLOG.read_text(encoding="utf-8") == changed and not Path("out").read_text()
    main.send_email.assert_called_once()


def test_pending_one_category_keeps_verified_list(run):
    def missing(params, url=None, **kw):
        if url and "math.AP" in url:
            return SimpleNamespace(content=listing(IDS, "Mon, 21 Dec 2026"))
        return mock_fetch(params, url)

    arxiv_http.request.side_effect = missing
    assert main.main() == 1
    s = issue().data
    assert s["status"] == "WAITING_ANNOUNCEMENT" and s["expected_papers"] is None
    assert s["categories"] == {"math.NA": 2}
    arxiv_http.request.reset_mock()
    arxiv_http.request.side_effect = mock_fetch
    assert not main.main()
    assert arxiv_http.request.call_count == 2
    assert "math.AP" in arxiv_http.request.call_args_list[0].kwargs["url"]


def test_limit_after_batch_and_missing_ids_resume(run):
    ids = [f"2612.{i:05d}" for i in range(101)]

    def partial(params, url=None, **kw):
        if url:
            return SimpleNamespace(content=listing(ids))
        batch = params["id_list"].split(",")
        if len(batch) == 1:
            raise arxiv_http.RateLimited(1800000000)
        return SimpleNamespace(content=feed(batch))

    arxiv_http.request.side_effect = partial
    assert main.main() == 1
    s = issue().data
    assert s["status"] == "RATE_LIMITED" and s["retry_after"].endswith("+08:00")
    assert s["expected_papers"] == 101 and s["fetched_papers"] == 100
    arxiv_http.request.side_effect = lambda *a, **kw: SimpleNamespace(content=feed([]))
    with pytest.raises(ValueError, match="API"):
        main.main()
    assert issue().data["status"] == "FETCH_FAILED" and issue().data["fetched_papers"] == 100
    arxiv_http.request.reset_mock()
    arxiv_http.request.side_effect = mock_fetch
    assert not main.main()
    assert arxiv_http.request.call_count == 1 and run.call_count == 101
    assert arxiv_http.request.call_args.args[0]["id_list"] == ids[-1]


def test_confirmed_zero_needs_every_category_and_weekend_never_runs(run):
    arxiv_http.request.side_effect = lambda *a, **kw: SimpleNamespace(content=listing([]))
    assert not main.main()
    assert issue().data["status"] == "EMPTY_CONFIRMED"
    assert issue().preflight()
    assert arxiv_http.request.call_count == 2 and not run.called
    for day in ("2026-12-20", "2026-11-12"):
        skipped = DailyStatus(day)
        assert skipped.preflight() and skipped.data["status"] == "NOT_SCHEDULED"
        assert daily_alert.finish(skipped) == 0
    main.send_email.assert_not_called()
    daily_alert.deliver.assert_not_called()


def test_interrupted_only_retries_missing_paper(run):
    original = run.side_effect
    run.side_effect = lambda p, *a: (-1, None) if "31002" in p.title else original(p, *a)
    assert main.main() == 1
    assert issue().data["status"] == "ANALYSIS_PARTIAL" and issue().data["analyzed_papers"] == 2
    assert not Path("out").exists()
    run.reset_mock()
    run.side_effect = original
    assert not main.main()
    run.assert_called_once()
    assert "31002" in run.call_args.args[0].title


def test_check_only_cannot_overwrite_state_or_send(run, monkeypatch):
    before = issue().path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["main.py", "--announcement-date", DAY, "--check-list"])
    assert main.main() == 0 and issue().path.read_bytes() == before
    assert not main.send_email.called and not run.called


@pytest.mark.parametrize("reason", ["ai_credentials", "ai_quota"])
def test_credentials_stop_workers_and_alert_early_only_once(run, monkeypatch, reason):
    run.side_effect = config.AIConfigurationError("key-must-not-appear", reason)
    assert main.main() == 1 and run.call_count == 1
    assert issue().data["reason"] == reason and issue().data["status"] == "CONFIG_ERROR"
    assert daily_alert.finish(issue()) == 1
    monkeypatch.setenv("TRACKER_SLOT", "final")
    assert daily_alert.finish(issue()) == 1
    daily_alert.deliver.assert_called_once()
    msg = daily_alert.deliver.call_args.args[0]
    assert DAY in msg["Subject"] and "owner/tracker/actions/runs/101" in msg.get_content()
    assert "key-must-not-appear" not in msg.get_content() and "unshared" not in msg.get_content()
    assert "key-must-not-appear" not in issue().path.read_text(encoding="utf-8")
    assert receipt(DAYS / "alert.json") == "sent"
    main.send_email.assert_not_called()


def test_only_final_slot_alerts_for_transient_failure(run, monkeypatch):
    arxiv_http.request.side_effect = arxiv_http.RateLimited(1800000000)
    for slot in ("primary", "noon", "evening", "midnight", "final", "final"):
        monkeypatch.setenv("TRACKER_SLOT", slot)
        assert main.main() == daily_alert.finish(issue()) == 1
        assert daily_alert.deliver.call_count == int(slot == "final")
    text = daily_alert.deliver.call_args.args[0].get_content()
    assert "合计 未知" in text and "最早重试时间" in text and "限流" in text


def test_uncertain_alert_receipt_prevents_repeat_and_missing_smtp_is_optional(run, monkeypatch):
    monkeypatch.setenv("TRACKER_SLOT", "final")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    state = issue()
    state.update("IN_PROGRESS", stage="analysis", analyzed_papers=2)
    assert daily_alert.finish(state) == 1 and issue().data["status"] == "INTERRUPTED"
    daily_alert.deliver.assert_not_called()
    monkeypatch.setenv("SMTP_PASSWORD", "temporary")
    daily_alert.deliver.side_effect = daily_alert.DeliveryUnknown("server disconnected")
    for _ in range(2):
        assert daily_alert.finish(issue()) == 1
    daily_alert.deliver.assert_called_once()
    assert receipt(DAYS / "alert.json") == "unknown"


def test_confirmed_alert_rejection_retries_on_rerun(run, monkeypatch):
    monkeypatch.setenv("TRACKER_SLOT", "final")
    monkeypatch.setenv("TARGET_OUTCOME", "failure")
    daily_alert.deliver.side_effect = [OSError("denied"), True]
    assert daily_alert.finish(issue()) == 1
    assert receipt(DAYS / "alert.json") == "failed"
    assert issue().data["reason"] == "blog_checkout"
    assert daily_alert.finish(issue()) == 1
    assert receipt(DAYS / "alert.json") == "sent"


def test_missing_credentials_and_billing_errors_are_distinct_from_throttling(monkeypatch):
    monkeypatch.setitem(config.PROVIDER_CONFIG["deepseek"], "api_key", "")
    with pytest.raises(config.AIConfigurationError, match="缺少 API Key"):
        config.AIClient("deepseek", "fake")
    monkeypatch.setitem(config.PROVIDER_CONFIG["deepseek"], "api_key", "fake-local")
    client = config.AIClient("deepseek", "fake")
    for message, reason in (("Insufficient Balance", "ai_quota"), ("invalid_api_key", "ai_credentials")):
        client.completion_fn = Mock(side_effect=RuntimeError(message))
        with pytest.raises(config.AIConfigurationError) as err:
            client.chat_completion(messages=[])
        assert err.value.reason == reason
        client.completion_fn.assert_called_once()
    assert config.permanent_ai_error(RuntimeError("HTTP 429 too many requests")) is None


def test_no_blog_and_no_smtp_complete_without_optional_delivery(run, monkeypatch):
    monkeypatch.delenv("REPORT_TARGET_REPOSITORY")
    monkeypatch.setenv("TRACKER_MAIL", "false")
    main.send_email.return_value = None
    assert not main.main()
    assert daily_alert.finish(issue()) == 0
    assert issue().data["blog_status"] == issue().data["email_status"] == "disabled"
    assert issue().preflight()
    assert not daily_alert.deliver.called


@pytest.mark.parametrize("lose_archive", [False, True])
def test_missing_receipt_and_unpublished_blog_cannot_repeat_known_mail(run, monkeypatch, lose_archive):
    assert not main.main()
    assert daily_alert.finish(issue()) == 1
    assert issue().data["email_status"] == "sent" and not BLOG.exists()
    (DAYS / "email.json").unlink()
    if lose_archive:
        (DAYS / "delivery.json").write_text("{", encoding="utf-8")
    no_external_services()
    assert not issue().preflight()
    with pytest.raises(RuntimeError, match="状态不明"):
        main.main()
    assert receipt(DAYS / "email.json") == "unknown"
    assert publish(monkeypatch) == 1 and issue().data["blog_published"]
    main.send_email.assert_called_once()


def test_unavailable_history_defers_without_confusing_with_empty_day(run, monkeypatch):
    monkeypatch.setenv("TRACKER_HISTORY", "UNKNOWN")
    shutil.rmtree("report_target")
    state = issue()
    state.update("REPORT_READY", report_verified=True, blog_status="pending")
    for slot in ("noon", "final", "final"):
        monkeypatch.setenv("TRACKER_SLOT", slot)
        assert issue().preflight() and daily_alert.finish(issue()) == 1
        assert daily_alert.deliver.call_count == int(slot == "final")
        assert issue().data["status"] == "HISTORY_UNKNOWN"
    assert "主任务历史" in daily_alert.deliver.call_args.args[0].get_content()
    assert not arxiv_http.request.called and not main.send_email.called and not run.called


@pytest.mark.parametrize("port", [465, 587])
@pytest.mark.parametrize("case,expected", [
    ("sent", "sent"), ("rejected", "failed"), ("disconnect", "unknown"), ("partial", "unknown"),
])
def test_shared_mail_transport_preserves_smtp_outcomes(run, monkeypatch, port, case, expected):
    import mail_transport

    client = Mock()
    server = client.return_value
    server.sendmail.return_value = {}
    if case == "rejected":
        server.sendmail.side_effect = mail_transport.smtplib.SMTPDataError(550, b"not accepted")
    elif case == "disconnect":
        server.sendmail.side_effect = mail_transport.smtplib.SMTPServerDisconnected("unknown")
    elif case == "partial":
        server.sendmail.return_value = {"b@example.invalid": (550, b"not accepted")}
    monkeypatch.setattr(mail_transport.smtplib, "SMTP", client)
    monkeypatch.setattr(mail_transport.smtplib, "SMTP_SSL", client)
    monkeypatch.setattr(mail_transport.ssl, "create_default_context", Mock())
    monkeypatch.setenv("SMTP_PORT", str(port))
    monkeypatch.setenv("EMAIL_TO", "a@example.invalid, b@example.invalid")
    daily_alert.alert_once(issue(), send=mail_transport.deliver)
    assert receipt(DAYS / "alert.json") == expected
    server.login.assert_called_once()
    server.quit.assert_called_once()
    assert server.starttls.call_count == int(port == 587)
    sender, recipients, data = server.sendmail.call_args.args
    assert sender == "from@example.invalid" and recipients == ["a@example.invalid", "b@example.invalid"]
    assert data.isascii() and "unshared" not in data


@pytest.mark.parametrize("damaged", ["{", '{"status":[]}', '{"status":"new"}'])
def test_malformed_receipts_never_automatically_repeat_mail_or_alert(run, monkeypatch, damaged):
    assert not main.main() and publish(monkeypatch) == 0
    for filename in ("email.json", "alert.json"):
        (DAYS / filename).write_text(damaged, encoding="utf-8")
    monkeypatch.setenv("TRACKER_SLOT", "final")
    no_external_services()
    assert not issue().preflight()
    with pytest.raises(RuntimeError, match="状态不明"):
        main.main()
    assert daily_alert.finish(issue()) == 1
    assert issue().data["reason"] == "email_unknown"
    main.send_email.assert_called_once()
    daily_alert.deliver.assert_not_called()
