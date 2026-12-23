"""用 CLI 替身和临时目标目录验证 Actions 的进度恢复与文件选择，不使用真实令牌。"""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import restore_progress as restore


def test_restore_only_matching_day_branch_repository_and_workflow(monkeypatch):
    def artifact(run, branch="main", repo=42, day="2026-12-22"):
        return dict(id=run, expired=False, name=f"tracker-progress-{day}-{run}-1",
                    workflow_run=dict(id=run, head_branch=branch, head_repository_id=repo))

    downloads = []

    def gh(*args):
        if args[:2] == ("run", "download"):
            downloads.append(args)
            return ""
        if "--paginate" in args:
            return json.dumps([{"artifacts": [
                artifact(9, day="2026-12-21"), artifact(8, branch="other"), artifact(7, repo=99),
                artifact(6), artifact(5), {**artifact(4), "expired": True},
            ]}, {"artifacts": [artifact(3), artifact(2)]}])
        run = int(args[-1].split("/")[-1])
        return json.dumps(dict(created_at="2026-12-21T17:00:00Z", repository={"id": 42},
                               head_branch="main", workflow_id=2 if run == 6 else 1,
                               event="pull_request" if run == 5 else "schedule"))

    monkeypatch.setattr(restore, "gh", gh)
    assert restore.restore("test/repo", "10", "", False) == dt.date(2026, 12, 22)
    assert downloads == [("run", "download", "3", "--repo", "test/repo", "--name",
                          "tracker-progress-2026-12-22-3-1", "--dir", ".tracker-state")]
    assert restore.restore("test/repo", "10", "2026-12-19", True) == dt.date(2026, 12, 19)
    assert len(downloads) == 1
    with pytest.raises(ValueError):
        restore.restore("test/repo", "10", "2026-12-19\ninjected=true", False)


@pytest.mark.skipif(os.name != "posix", reason="对应 ubuntu-latest 环境的 bash 步骤")
def test_blog_copy_only_named_final_and_propagates_commit_failure(tmp_path):
    import textwrap
    workflow = (ROOT / ".github/workflows/daily_paper_analysis.yml").read_text(encoding="utf-8")
    # 使用生产工作流的原始 shell 片段，只替换 git，禁止任何真实 Git 操作。
    publish = workflow.split("    - name: Publish only the verified daily report", 1)[1].split("\n    - name:", 1)[0]
    bash = textwrap.dedent(publish.split("      run: |\n", 1)[1])
    mock = '''git() {
        echo "$1" >> "$EVENTS"
        if [[ $1 == commit && $FAIL == yes ]]; then return 7; fi
        if [[ $1 == show ]]; then
            if [[ $FAIL == stale ]]; then printf "stale"; else cat -- "${2#FETCH_HEAD:}"; fi
        fi
        return 0
    }
    '''
    (tmp_path / "results").mkdir()
    (tmp_path / "report_target").mkdir()
    name = "arxiv_analysis_2026-12-22.md"
    final = tmp_path / "results" / name
    final.write_text("complete")
    (tmp_path / "results/arxiv_analysis_checkpoint.md").write_text("partial")
    events = tmp_path / "commands"
    env = dict(os.environ, REPORT_DATE="2026-12-22", REPORT_TARGET_PATH="content/arxivanalysis",
               REPORT_FILE="results/" + name, EVENTS=str(events), FAIL="no")

    def run(**patch):
        return subprocess.run(["bash", "-c", mock + bash], cwd=tmp_path, capture_output=True,
                              env={**env, **patch}).returncode

    assert run(REPORT_FILE="results/arxiv_analysis_checkpoint.md") != 0
    assert run(REPORT_TARGET_PATH="../escape") != 0 and not events.exists()
    assert run() == 0
    published = tmp_path / "report_target/content/arxivanalysis" / name
    assert published.read_text() == "complete"
    assert run() == 0
    assert events.read_text().count("push") == 1
    final.write_text("different")
    assert run() != 0 and published.read_text() == "complete"
    published.unlink()
    assert run(FAIL="yes") == 7 and events.read_text().count("push") == 1
    published.unlink()
    assert run(FAIL="stale") != 0 and events.read_text().count("push") == 2


@pytest.mark.parametrize("time,cron,slot", [
    ("02:40", "40 2 * * *", "primary"), ("04:13", "0 4 * * *", "noon"),
    ("10:05", "0 10 * * *", "evening"), ("16:11", "0 16 * * *", "midnight"),
    ("22:04", "0 22 * * *", "final"),
])
def test_five_slots_one_friday_even_after_beijing_midnight(time, cron, slot):
    day, name = restore.target_day(f"2026-12-18T{time}:00Z", schedule=cron)
    assert day == dt.date(2026, 12, 18) and name == slot


def test_manual_date_and_delayed_schedule():
    when = "2026-12-21T00:07:00Z"
    assert restore.target_day(when, schedule="0 22 * * *") == (dt.date(2026, 12, 20), "final")
    assert restore.target_day(when, "2026-12-17") == (dt.date(2026, 12, 17), "manual")
    assert restore.target_day("2026-12-21T16:03:00Z") == (dt.date(2026, 12, 22), "manual")


@pytest.mark.parametrize("prior,expected", [
    (None, "NOT_STARTED"), ("in_progress", "RUNNING"), ("queued", "RUNNING"),
    ("failure", "INTERRUPTED"), ("success", "FINISHED"),
])
def test_history_excludes_check_only_other_branches_and_recovery(monkeypatch, prior, expected):
    current = dict(id=3, workflow_id=2, head_branch="main", created_at="2026-12-22T22:01:00Z",
                   run_started_at="2026-12-24T01:00:00Z", run_attempt=2)
    primary = dict(id=1, head_branch="main", event="schedule", display_title="arXiv Daily 10:40",
                   status=prior if prior in ("queued", "in_progress") else "completed", conclusion=prior)
    runs = [dict(primary, event="workflow_dispatch"), dict(primary, head_branch="other"),
            dict(primary, display_title="arXiv Recovery")]
    if prior:
        runs.append(primary)
    requests = []

    def gh(*args):
        requests.append(args[-1])
        if "workflows/2/runs?" in args[-1]:
            assert "created=2026-12-22" in args[-1]
            return json.dumps([{"workflow_runs": runs}])
        if "artifacts?" in args[-1]:
            return '[{"artifacts":[]}]'
        return json.dumps(current)

    monkeypatch.setattr(restore, "gh", gh)
    outputs = {}
    assert restore.restore("test/repo", "3", "", False, schedule="0 22 * * *",
                           publish=outputs.update) == dt.date(2026, 12, 22)
    assert outputs["history"] == expected and outputs["slot"] == "final"
    assert any("artifacts?" in url for url in requests) == (expected != "RUNNING")


def test_history_query_failure_cannot_be_treated_as_missing_run(monkeypatch):
    def gh(*args):
        if "--paginate" in args:
            raise subprocess.CalledProcessError(1, "gh")
        return json.dumps(dict(id=3, workflow_id=2, head_branch="main", created_at="2026-12-22T22:00:00Z"))
    monkeypatch.setattr(restore, "gh", gh)
    with pytest.raises(subprocess.CalledProcessError):
        restore.restore("test/repo", "3", "", False, schedule="0 22 * * *")


@pytest.mark.parametrize("response", ["[]", "error page", "{}", None])
def test_partial_history_outage_still_restores_alert_receipts(monkeypatch, response):
    requests = []

    def gh(*args):
        requests.append(args[-1])
        if "workflows/2/runs?" in args[-1]:
            if response is None:
                raise subprocess.TimeoutExpired("gh", 90)
            return response
        if "artifacts?" in args[-1]:
            return '[{"artifacts":[]}]'
        return json.dumps(dict(id=3, workflow_id=2, head_branch="main", created_at="2026-12-22T22:00:00Z"))

    monkeypatch.setattr(restore, "gh", gh)
    outputs = {}
    restore.restore("test/repo", "3", "", False, schedule="0 22 * * *", publish=outputs.update)
    assert outputs["history"] == "UNKNOWN" and outputs["slot"] == "final"
    assert any("artifacts?" in arg for arg in requests)


def test_weekend_does_not_query_history_or_artifacts(monkeypatch):
    calls = []

    def gh(*args):
        calls.append(args)
        return json.dumps({"created_at": "2026-12-19T10:03:00Z"})

    monkeypatch.setattr(restore, "gh", gh)
    outputs = {}
    restore.restore("test/repo", "3", "", False, schedule="0 10 * * *", publish=outputs.update)
    assert outputs["history"] == "NOT_SCHEDULED" and outputs["scheduled"] == "false"
    assert len(calls) == 1


@pytest.mark.parametrize("requested,expected", [("", "2026-12-22"), ("2026-12-18", "2026-12-18")])
def test_manual_rerun_preserves_original_check_only_and_date(monkeypatch, requested, expected):
    calls = []

    def gh(*args):
        calls.append(args)
        return json.dumps({"created_at": "2026-12-21T17:01:00Z", "run_started_at": "2026-12-24T10:00:00Z",
                           "event": "workflow_dispatch", "run_attempt": 3})

    monkeypatch.setattr(restore, "gh", gh)
    outputs = {}
    restore.restore("test/repo", "3", requested, True, publish=outputs.update)
    assert str(outputs["day"]) == expected and outputs["slot"] == "manual"
    assert len(calls) == 1 and "history" not in outputs


def test_preflight_and_failure_summary_need_no_installed_packages(tmp_path):
    # 安装依赖本身就可能失败。禁用 site-packages 后直接执行工作流的两个入口。
    env = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME"}}
    env.update(REPORT_DATE="2026-12-22", TRACKER_SLOT="final", TRACKER_HISTORY="INTERRUPTED",
               GITHUB_OUTPUT=str(tmp_path / "out"), GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
               PYTHONUTF8="1", PREP_OUTCOME="success", INSTALL_OUTCOME="failure")

    def cli(action):
        return subprocess.run([sys.executable, "-S", "-B", str(ROOT / "src" / "daily_status.py"), action],
                              env=env, cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=30)

    start = cli("prepare")
    assert start.returncode == 0, start.stderr
    assert "skip=false" in (tmp_path / "out").read_text()
    done = cli("finish")
    assert done.returncode == 1 and "SMTP" in done.stdout, done.stderr
    summary = (tmp_path / "summary").read_text(encoding="utf-8")
    assert "2026-12-22" in summary and "SETUP_FAILED" in summary and "合计 未知" in summary
    state = tmp_path / ".tracker-state" / "days" / "2026-12-22"
    assert not (state / "alert.json").exists()
    assert json.loads((state / "status.json").read_text(encoding="utf-8"))["reason"] == "setup_failed"
