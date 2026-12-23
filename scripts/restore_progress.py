"""在可信 GitHub Actions 作业间恢复同一公告日的进度，无需博客写令牌。"""
import datetime as dt
import json
import os
import re
import subprocess
from urllib.parse import urlencode


# 每个时段使用单独的 cron，即使 runner 排队跨过午夜，也按触发时段确定归属。
BEIJING = dt.timezone(dt.timedelta(hours=8))
SLOTS = {
    '40 2 * * *': 'primary', '0 4 * * *': 'noon', '0 10 * * *': 'evening',
    '0 16 * * *': 'midnight', '0 22 * * *': 'final',
}


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True, timeout=90)


def target_day(created_at, requested_day="", schedule=""):
    # rerun 可能隔天执行，按首次启动时的北京时间推导日期。
    created = dt.datetime.fromisoformat(created_at.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    if requested_day:
        return dt.date.fromisoformat(requested_day), "manual"
    if not schedule:
        return created.astimezone(BEIJING).date(), "manual"
    slot = SLOTS[schedule]
    minute, hour = map(int, schedule.split()[:2])
    nominal = created.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if nominal > created + dt.timedelta(minutes=5):
        nominal -= dt.timedelta(days=1)
    local = nominal.astimezone(BEIJING).date()
    return local - dt.timedelta(days=int(slot in {"midnight", "final"})), slot


def primary_history(base, current, day):
    """只认本分支 10:40 的正式调度。手动核对、备用运行和绿色状态均不能证明交付。"""
    query = urlencode({"event": "schedule", "branch": current["head_branch"],
                       "created": day.isoformat(), "per_page": 100})
    pages = json.loads(gh("api", "--paginate", "--slurp",
                          f"{base}/workflows/{current['workflow_id']}/runs?{query}"))
    if not pages:
        raise ValueError("无法确认主任务历史")
    candidates = [run for page in pages for run in page["workflow_runs"]
                  if run["id"] != current["id"] and run["event"] == "schedule"
                  and run["head_branch"] == current["head_branch"]
                  and run["display_title"] == "arXiv Daily 10:40"]
    if not candidates:
        return "NOT_STARTED"
    if any(run["status"] != "completed" for run in candidates):
        return "RUNNING"
    last = max(candidates, key=lambda run: run["id"])
    return "FINISHED" if last["conclusion"] == "success" else "INTERRUPTED"


def restore(repo, run_id, requested_day, check_only, *, schedule="", publish=None):
    base = f"repos/{repo}/actions"
    current = json.loads(gh("api", f"{base}/runs/{run_id}"))
    day, slot = target_day(current["created_at"], requested_day, schedule)
    if publish:
        from daily_status import scheduled
        active = scheduled(day)
        publish(day=day, slot=slot, scheduled=str(active).lower())
        if not active:
            publish(history="NOT_SCHEDULED")
            return day
    if check_only:
        return day
    try:
        history = "CURRENT" if slot in {"manual", "primary"} else primary_history(base, current, day)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
        # 未查到主任务与查询失败不同。仍尝试恢复工件，以保留告警回执和已完成的工作。
        history = "UNKNOWN"
        print("::warning::主任务历史查询失败，本轮暂停分析和投递")
    print("目标公告日", day, "时段", slot, "主任务", history)
    if publish:
        publish(history=history)
    if history == "RUNNING":
        return day
    pages = json.loads(gh("api", "--paginate", "--slurp", f"{base}/artifacts?per_page=100"))
    if not pages:
        raise ValueError("无法确认进度工件，禁止从头投递")
    pattern = re.compile(rf"tracker-progress-{day}-(\d+)-\d+")
    artifacts = sorted((a for page in pages for a in page["artifacts"]), key=lambda a: a["id"], reverse=True)
    for artifact in artifacts:
        match = pattern.fullmatch(artifact["name"])
        if artifact["expired"] or not match:
            continue
        origin = artifact.get("workflow_run") or {}
        if (str(origin.get("id")) != match[1] or origin.get("head_branch") != current["head_branch"]
                or origin.get("head_repository_id") != current["repository"]["id"]):
            continue
        source = json.loads(gh("api", f"{base}/runs/{origin['id']}"))
        if (source["workflow_id"] != current["workflow_id"]
                or source["event"] not in {"schedule", "workflow_dispatch"}):
            continue
        # 只恢复明确命名的状态工件。内容由程序另行校验，绝不执行其中的代码。
        gh("run", "download", match[1], "--repo", repo, "--name", artifact["name"],
           "--dir", ".tracker-state")
        print("恢复进度", artifact["name"])
        break
    return day


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key, value in values.items():
            stream.write(f"{key}={value}\n")


if __name__ == "__main__":
    restore(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"],
            os.getenv("REPORT_DATE", "").strip(), os.getenv("CHECK_ONLY") == "true",
            schedule=os.getenv("TRACKER_SCHEDULE", ""), publish=output)
