"""按公告日保存可复核的结果。检查与告警仅使用标准库，依赖安装失败时仍可运行。"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys

from cache import atomic_json, fingerprint

BEIJING = dt.timezone(dt.timedelta(hours=8))
DONE = {"COMPLETE", "NOT_SCHEDULED", "EMPTY_CONFIRMED"}


def scheduled(day):
    schedule = Path(__file__).resolve().parents[1] / "arxiv_schedule.json"
    exceptions = json.loads(schedule.read_text(encoding="utf-8")) if schedule.exists() else {}
    return day.weekday() < 5 and not exceptions.get(str(day), {}).get("no_announcement")


def blog_path(day):
    """只读 checkout 中指定目录的正式文件，禁止读到其他仓库文件或符号链接。"""
    if not os.getenv("REPORT_TARGET_REPOSITORY"):
        return None
    root = Path("report_target").resolve(strict=True)
    subdir = os.getenv("REPORT_TARGET_PATH") or "content/arxivanalysis"
    path = root / subdir / f"arxiv_analysis_{day}.md"
    if (Path(subdir).is_absolute() or ".." in Path(subdir).parts or ".git" in Path(subdir).parts
            or path.resolve() != path or not path.is_relative_to(root)):
        raise ValueError("博客路径不在目标仓库的普通内容目录")
    return path


def file_digest(path):
    # 仓库文本可在 Windows 与 Linux 之间换行，比较统一的 Markdown 文本。
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def receipt(path):
    if not path.exists():
        return "new"
    try:
        status = json.loads(path.read_text(encoding="utf-8"))["status"]
        return status if status in {"sent", "failed", "disabled", "sending", "unknown"} else "unknown"
    except (OSError, ValueError, TypeError, KeyError):
        # 投递回执损坏不能视为从未发过。
        return "unknown"


class DailyStatus:
    def __init__(self, day, state=".tracker-state"):
        self.day = dt.date.fromisoformat(str(day)).isoformat()
        self.root = Path(state) / "days" / self.day
        self.path = self.root / "status.json"
        self.delivery = self.root / "delivery.json"
        self.data = {}
        if self.path.is_file():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and saved.get("report_date") == self.day:
                    self.data = saved
            except ValueError:
                # 官方清单、逐篇结果和投递回执都单独校验，状态摘要可从这些材料重建。
                pass
        self.data.update(report_date=self.day, slot=os.getenv("TRACKER_SLOT", "local"),
                         primary_run=os.getenv("TRACKER_HISTORY", "LOCAL"),
                         run_id=os.getenv("GITHUB_RUN_ID"), attempt=os.getenv("GITHUB_RUN_ATTEMPT"))

    def update(self, status=None, **fields):
        if status:
            self.data["status"] = status
        self.data.update(fields, updated_at=dt.datetime.now(BEIJING).isoformat())
        atomic_json(self.path, self.data)

    def start_listing(self):
        self.update("IN_PROGRESS", stage="announcement", reason="", categories={}, announcement_ready=False,
                    expected_papers=None, fetched_papers=0, analyzed_papers=0, retry_after=None, reading_stats={},
                    report_verified=False, blog_published=False)

    def category(self, counts):
        self.update(categories=dict(counts))

    def listing(self, manifest):
        self.update(stage="metadata", categories=manifest["counts"], announcement_ready=True,
                    expected_papers=manifest["expected"], announcement_sha256=manifest["sha256"])

    def rate_limited(self, retry_at):
        self.update("RATE_LIMITED", reason="arxiv_429",
                    retry_after=dt.datetime.fromtimestamp(retry_at, BEIJING).isoformat())

    def record_report(self, path, signature, body, *, published=False):
        email_path = self.root / "email.json"
        # 博客可证明已发布，不能证明邮件没发过。工件丢失时禁止自动重复投递。
        # 成品也损坏时可能从逐篇记录重建，同样需要保留上轮投递证据。
        previous = self.data.get("email_status")
        if (receipt(email_path) == "new" and
                (previous in {"sent", "sending", "unknown"} or
                 (published and os.getenv("TRACKER_MAIL") == "true"))):
            atomic_json(email_path, {"signature": signature, "status": "unknown"})
        # 将成品与正文同时保存。即使缓存过期，单独补发也不必重建整份导读。
        payload = dict(day=self.day, report=path.read_text(encoding="utf-8"), body=body, signature=signature)
        atomic_json(self.delivery, {"payload": payload, "digest": fingerprint(payload)})
        self.update("REPORT_READY", stage="delivery", report_verified=True, report_sha256=file_digest(path),
                    reason="", email_status=receipt(email_path))

    def read_report(self):
        if not self.delivery.exists():
            return None
        try:
            obj = json.loads(self.delivery.read_text(encoding="utf-8"))
            payload = obj["payload"]
            if (payload["day"] == self.day and fingerprint(payload) == obj["digest"]
                    and isinstance(payload["body"], str) and isinstance(payload["report"], str)
                    and isinstance(payload["signature"], str)):
                return payload
        except (KeyError, ValueError, TypeError):
            pass
        return None

    def delivery_result(self, email, blog):
        # 邮件发送和博客发布可以各自成功，不能用其中一个替另一个签收。
        mail_ok = email in ("sent", "disabled")
        blog_ok = blog in ("published", "disabled")
        if mail_ok and blog_ok:
            status, reason = "COMPLETE", ""
        elif not mail_ok:
            status = "DELIVERY_FAILED"
            reason = "email_failed" if email == "failed" else "email_unknown"
        elif blog == "pending":
            status, reason = "REPORT_READY", ""
        else:
            status, reason = "DELIVERY_FAILED", "blog_failed"
        self.update(status, email_status=email, email_sent=email == "sent",
                    blog_status=blog, blog_published=blog == "published",
                    stage="done" if status == "COMPLETE" else "delivery", reason=reason)

    def preflight(self):
        """完成且未变的成品只读校验，不安装分析依赖、不调用 arXiv 或模型。"""
        if not scheduled(dt.date.fromisoformat(self.day)):
            self.update("NOT_SCHEDULED", stage="calendar", reason="")
            return True
        if self.data["primary_run"] == "UNKNOWN":
            self.update("HISTORY_UNKNOWN", stage="history", reason="history_unknown")
            return True
        target = blog_path(self.day)
        requested = {s.strip() for s in (os.getenv("ARXIV_CATEGORIES") or "math.NA,math.AP").split(",")
                     if s.strip()}
        previous = self.data
        same_scope = requested == set(previous.get("categories") or {})
        if (same_scope and requested and previous.get("status") == "EMPTY_CONFIRMED"
                and previous.get("announcement_ready") and previous.get("expected_papers") == 0
                and previous["categories"] == dict.fromkeys(requested, 0)
                and previous.get("announcement_sha256") == hashlib.sha256(b"").hexdigest()
                and (target is None or not target.exists())):
            return True
        if same_scope and previous.get("status") == "COMPLETE" and previous.get("report_verified"):
            cached = self.read_report()
            digest = previous.get("report_sha256")
            local_ok = cached and hashlib.sha256(cached["report"].encode()).hexdigest() == digest
            remote_ok = target is None or (target.is_file() and file_digest(target) == digest)
            email = receipt(self.root / "email.json")
            mail_ok = email == "sent" or (email == "disabled" and os.getenv("TRACKER_MAIL") != "true")
            if local_ok and remote_ok and mail_ok:
                self.delivery_result(email, "published" if target else "disabled")
                return True
        self.update("IN_PROGRESS", stage="setup", reason="", blog_published=False, report_verified=False)
        return False


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in values.items():
            out.write(f"{key}={value}\n")


if __name__ == "__main__":
    issue = DailyStatus(os.environ["REPORT_DATE"])
    if sys.argv[1] == "prepare":
        skip = issue.preflight()
        print(issue.day, issue.data["status"], "本轮不执行分析" if skip else "检查公告及未完成阶段")
        output(skip=str(skip).lower())
    elif sys.argv[1] == "finish":
        from daily_alert import finish
        sys.exit(finish(issue))
    else:
        raise ValueError("无效的日报阶段")
