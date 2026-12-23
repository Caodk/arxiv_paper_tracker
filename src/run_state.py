"""只恢复与本期论文、研究配置相符的已校验结果。进度不存 PDF、作者备注和密钥。"""
import datetime as dt
import json
import logging
import os
from pathlib import Path
import re

import arxiv_http
import config
from analyzer import ANALYSIS_SCHEMA_VERSION, classification_key, valid_analysis, valid_reading_meta
from announcements import BEIJING, merged_manifest, short_id, verify
from daily_status import blog_path, receipt
from cache import atomic_json, fingerprint, public_analysis_meta
from translator import TRANSLATION_SCHEMA_VERSION, consistent_math, translation_key
from pdf_reader import READING_PROTOCOL

logger = logging.getLogger(__name__)


def usable_result(result):
    """线程执行结束不等于论文处理成功。恢复进度时也必须使用同一套检查。"""
    level, data = result
    if not data:
        return False
    paper = data[0]
    if getattr(paper, "forced_authors", ()) and level != 1:
        return False
    if level == 1:
        return (valid_analysis(data[1])
                and consistent_math(getattr(paper, "abstract_translation", ""), paper))
    if level == 2:
        return consistent_math(data[1], paper)
    return (level == 0 and not getattr(paper, "tracked_authors", ())
            and bool(data[1]) and consistent_math(data[2], paper, title_only=True))


def verify_report(text, listing):
    """对新生成和博客上已存在的日报使用相同的独立公告与正文校验。"""
    header = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
    if not header or not verify(text, listing) or not listing["expected"]:
        return False
    required = dict(report_date=listing["date"], partial_run="False", skipped_papers="0",
                    completed_papers=str(listing["expected"]), total_papers=str(listing["expected"]),
                    announcement_sha256=listing["sha256"])
    return all(re.findall(rf"^{name}:[ \t]*(.*)$", header[1], re.M) == [str(value)]
               for name, value in required.items())


class Delivery:
    """补交成品不依赖模型、论文对象或 PDF。"""

    def __init__(self, day, signature):
        self.day, self.signature = day, signature
        self.root = Path(arxiv_http.STATE) / "days" / self.day
        self.filename = f"arxiv_analysis_{self.day}.md"
        self.receipt = self.root / "email.json"

    def email_status(self):
        status = receipt(self.receipt)
        if status == "sent":
            record = json.loads(self.receipt.read_text(encoding="utf-8"))
            if record.get("signature") != self.signature:
                logger.warning("本日已发过邮件，本次配置或论文有变化，避免重复发送")
            return "sent"
        if status in {"new", "failed", "disabled"}:
            return status
        raise RuntimeError("本日邮件投递状态不明，请先核对收件箱。可使用 --no-email 只恢复博客")

    def mark_email(self, status):
        atomic_json(self.receipt, {"signature": self.signature, "status": status})

    def publishable(self):
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            # 输出仅在本次核验成功后出现。失败或周末没有可供工作流发布的路径。
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(f"report=results/{self.filename}\n")


def recover_delivery(journal, categories):
    """有正式报告时只校验清单与已保存的成品，不再运行 Atom、PDF 或模型。"""
    target = blog_path(journal.day)
    published = target is not None and target.is_file()
    saved = journal.read_report()
    if not published and not saved:
        return None

    journal.start_listing()
    listing = merged_manifest(dt.date.fromisoformat(journal.day), categories, journal=journal)
    journal.listing(listing)
    journal.update(stage="verify_blog")
    if saved and not verify_report(saved["report"], listing):
        saved = None
    if published:
        text = target.read_text(encoding="utf-8")
        if not verify_report(text, listing) or (saved and text != saved["report"]):
            journal.update("NEEDS_REVIEW", reason="blog_conflict")
            raise ValueError("同日报告与官方清单或已验证成品冲突，保留目标原文")
    elif saved:
        text = saved["report"]
    else:
        # 没有可信成品时，回到逐篇进度恢复。
        return None

    signature = saved["signature"] if saved else fingerprint(journal.day, text)
    progress = Delivery(journal.day, signature)
    body = saved["body"] if saved else f"## arXiv 论文分析报告 ({journal.day})\n\n完整日报请查阅附件。"
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = config.RESULTS_DIR / progress.filename
    temporary = path.with_suffix(".md.partial")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    journal.update(analyzed_papers=listing["expected"], fetched_papers=listing["expected"])
    journal.record_report(path, signature, body, published=published)
    if not published and target:
        progress.publishable()
    return progress, path, body, "published" if published else "pending" if target else "disabled"


class DailyProgress(Delivery):
    def __init__(self, papers, max_pages, thinking):
        self.auto_reading = max_pages == "auto"
        self.listing = papers.listing
        self.keys = {}
        # 更改页数、思考设置或研究兴趣时不能用旧进度绕过缓存失效。
        options = [
            ANALYSIS_SCHEMA_VERSION, TRANSLATION_SCHEMA_VERSION, READING_PROTOCOL, max_pages,
            config.ANALYSIS_THINKING_MODE if thinking is None else thinking,
            config.ANALYSIS_THINKING_MODEL, config.ANALYSIS_THINKING_EFFORT,
            config.ANALYSIS_THINKING_BUDGET, config.ANALYSIS_CLEANUP_ENABLED,
            config.ANALYSIS_CLEANUP_PROVIDER, config.ANALYSIS_CLEANUP_MODEL,
            config.ANALYSIS_CLEANUP_THINKING_MODE,
        ]
        for paper in papers:
            self.keys[paper.get_short_id()] = fingerprint(
                options, classification_key(paper), paper.tracked_authors, paper.forced_authors,
                paper.announcement_categories, getattr(paper, "forced_reading_level", None),
                translation_key(paper),
            )
        super().__init__(self.listing["date"], fingerprint(self.listing["sha256"], self.keys))

    def _path(self, paper):
        return self.root / "papers" / (self.keys[paper.get_short_id()] + ".json")

    def save(self, result):
        if not usable_result(result):
            raise ValueError("未完成论文不能保存为已完成")
        level, data = result
        paper = data[0]
        obj = {"id": paper.get_short_id(), "level": level, "text": data[1]}
        if level == 1:
            obj["translation"] = paper.abstract_translation
            obj["reading_level"] = getattr(paper, "reading_level", None)
            # 原始异常可能带有第三方请求内容，恢复成品不需要它们。
            obj["meta"] = public_analysis_meta(data[3])
        elif level == 0:
            obj["translation"] = data[2]
        atomic_json(self._path(paper), {"result": obj, "digest": fingerprint(obj)})

    def restore(self, paper):
        path = self._path(paper)
        if not path.exists():
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            obj = record["result"]
            if fingerprint(obj) != record["digest"] or obj["id"] != paper.get_short_id():
                raise ValueError("论文进度校验失败")
            level, text = obj["level"], obj["text"]
            if level == 1:
                depth = obj.get("reading_level")
                if self.auto_reading != (depth is not None) or not valid_reading_meta(obj["meta"], depth):
                    raise ValueError("阅读等级或实读范围不匹配")
                paper.reading_level = depth
                paper.abstract_translation = obj["translation"]
                data = (paper, text, None, obj["meta"])
            elif level == 2:
                data = (paper, text)
            else:
                data = (paper, text, obj["translation"])
            if usable_result((level, data)):
                return level, data
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            logger.warning("进度损坏，仅重做 %s", paper.get_short_id())
        return None

    def generated_at(self):
        # 同一份成品因邮件或推送失败重跑时，保留首个生成时刻，以便逐字节比较。
        path = self.root / "report.json"
        if path.is_file():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("signature") == self.signature:
                return dt.datetime.fromisoformat(saved["generated_at"])
        stamp = dt.datetime.now(BEIJING)
        atomic_json(path, {"signature": self.signature, "generated_at": stamp.isoformat()})
        return stamp

    def finalize(self, staging, groups):
        # 校验独立公告清单、实际完成集合和渲染出的 ID，防止同数错 ID 或残缺报告。
        ids = [short_id(row[0].get_short_id()) for rows in groups for row in rows]
        text = staging.read_text(encoding="utf-8")
        if not (len(ids) == len(set(ids)) == self.listing["expected"]
                and set(ids) == set(self.listing["ids"]) and verify_report(text, self.listing)):
            raise ValueError("报告与官方清单不一致，禁止发布")
        target = staging.with_name(self.filename)
        staging.replace(target)
        self.publishable()
        return target
