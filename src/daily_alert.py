"""工作流最后核实发布结果，再决定是否发送一次不含异常原文的告警。"""
import os
from email.message import EmailMessage

from cache import atomic_json
from daily_status import DONE, receipt
from mail_transport import deliver, DeliveryUnknown

REASONS = {
    "history_unknown": "无法查询主任务历史，已暂停本轮分析和投递，请核对 Actions 记录",
    "ai_credentials": "模型鉴权或服务商配置错误，请核对 Actions 密钥和模型设置",
    "ai_quota": "模型服务明确返回余额或配额不足",
    "not_announced": "公告尚未更新",
    "arxiv_429": "arXiv 仍在限流",
    "fetch_failed": "官方清单或按编号补取的元数据未通过校验",
    "unconfirmed_empty": "未取得可确认零篇的清单",
    "processing_failed": "论文分析、翻译或报告校验未完成",
    "blog_checkout": "无法读取目标仓库，请检查仓库名和令牌权限",
    "blog_conflict": "同日已有不同内容或不完整报告，请人工核对",
    "blog_failed": "博客推送或远端回读失败",
    "email_failed": "日报邮件发送失败",
    "email_unknown": "日报邮件投递结果不明，请先核对收件箱",
    "setup_failed": "运行环境或配置初始化失败",
    "interrupted": "运行被中断或超时",
}


def alert_once(issue, send=None):
    send = send or deliver
    path = issue.root / "alert.json"
    # 已发送、可能已发送、回执损坏都不会因手动 Re-run 再发一次。
    if receipt(path) not in {"new", "failed"}:
        return
    sender = os.getenv("EMAIL_FROM")
    addresses = [s.strip() for s in os.getenv("EMAIL_TO", "").split(",") if s.strip()]
    server, user, password = (os.getenv("SMTP_" + k) for k in ("SERVER", "USERNAME", "PASSWORD"))
    if not all((sender, addresses, server, user, password)):
        print("::warning::SMTP 未配置完整，告警保留在 Actions 摘要")
        return

    def save(status):
        atomic_json(path, dict(status=status, date=issue.day, run_id=os.getenv("GITHUB_RUN_ID")))

    msg = EmailMessage()
    msg["Subject"] = f"[arXiv 日报告警] {issue.day} 未完成"
    msg["From"], msg["To"] = sender, ", ".join(addresses)
    repo = os.getenv("GITHUB_REPOSITORY", "")
    run = os.getenv("GITHUB_RUN_ID", "")
    msg.set_content(summary(issue) + "\n\n"
                    f"查看本次记录  https://github.com/{repo}/actions/runs/{run}\n"
                    f"手动补跑  https://github.com/{repo}/actions/workflows/daily_paper_analysis.yml\n"
                    f"使用 report_date={issue.day} 并关闭 check_only。邮件结果不明时请先查收件箱。")
    save("sending")
    try:
        send(msg, server, int(os.getenv("SMTP_PORT") or "587"), user, password, sender, addresses)
    except DeliveryUnknown:
        save("unknown")
        print("::warning::告警投递状态不明，暂停自动重发")
    except Exception:
        save("failed")
        print("::error::告警邮件发送失败，请检查 SMTP 设置")
    else:
        save("sent")
        print("已发出本期失败告警")


def summary(issue):
    s = issue.data
    reason = REASONS.get(s.get("reason"), "请查看 Actions 中对应阶段")
    counts = "、".join(f"{k} {v}" for k, v in s.get("categories", {}).items()) or "尚未核准"
    total = s.get("expected_papers")
    lines = [
        f"公告日 {issue.day}　时段 {s['slot']}　主任务 {s['primary_run']}",
        f"状态 {s.get('status')}　阶段 {s.get('stage')}",
        f"公告 {counts}　合计 {total if total is not None else '未知'}",
        f"已抓取 {s.get('fetched_papers', 0)}　已分析 {s.get('analyzed_papers', 0)}",
        f"博客 {s.get('blog_status', '待核对')}　邮件 {s.get('email_status', '待核对')}",
    ]
    stats = s.get("reading_stats") or {}
    if isinstance(stats, dict) and stats:
        lines.extend([
            f"一级 A / B / C　{stats.get('A', 0)} / {stats.get('B', 0)} / {stats.get('C', 0)}　"
            f"二级 {stats.get('secondary', 0)}　不相关 {stats.get('unrelated', 0)}",
            f"输入图像页 {stats.get('images', 0)}　表格 {stats.get('tables', 0)}（文本表格 {stats.get('text_tables', 0)}）",
            f"恢复论文 {stats.get('restored', 0)}　阶段缓存命中 {stats.get('cache_hits', 0)}　"
            f"本地省去选页或分级 {stats.get('selection_saved', 0)}　免翻译 {stats.get('local_translations', 0)}　模型重试 {stats.get('retries', 0)}",
            f"分析轮次已报告的 Token　输入 {stats.get('prompt_tokens', '未知')}　"
            f"输出 {stats.get('completion_tokens', '未知')}　总计 {stats.get('total_tokens', '未知')}　"
            f"缺少用量的响应 {stats.get('unknown_usage', 0)}",
        ])
    if s["status"] not in DONE:
        lines.append(f"原因 {reason}")
        if s.get("retry_after"):
            lines.append(f"最早重试时间 {s['retry_after']}")
    return "\n".join(lines)


def finish(issue):
    """无论前序步骤是否失败，都在进度上传前记录本轮结果。"""
    env, s = os.environ, issue.data
    if env.get("TARGET_OUTCOME") == "failure":
        issue.update("DELIVERY_FAILED", stage="verify_blog", reason="blog_checkout",
                     blog_status="unknown", blog_published=False)
    elif env.get("PREP_OUTCOME") != "success" or env.get("INSTALL_OUTCOME") == "failure":
        issue.update("SETUP_FAILED", stage="setup", reason="setup_failed")
    elif env.get("VALIDATION_OUTCOME") == "failure":
        issue.update("CONFIG_ERROR", stage="setup", reason="ai_credentials")
    elif (s.get("status") in {"REPORT_READY", "DELIVERY_FAILED"}
          and s.get("report_verified") and s.get("blog_status") == "pending"):
        # git push 后工作流会从目标仓库重新读取文件，只有核对成功才算发布。
        blog = "published" if env.get("PUBLISH_OUTCOME") == "success" else "failed"
        issue.delivery_result(s.get("email_status", "unknown"), blog)
    elif s.get("status") in {None, "IN_PROGRESS", "REPORT_READY"}:
        issue.update("INTERRUPTED", reason="interrupted")

    report = summary(issue)
    print(report)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fp:
            fp.write("### 数学日报\n\n" + report.replace("\n", "  \n") + "\n")
    if s["status"] in DONE:
        return 0
    if s["status"] == "CONFIG_ERROR" or s["slot"] == "final":
        alert_once(issue)
    return 1
