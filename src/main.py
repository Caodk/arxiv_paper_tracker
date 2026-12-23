#!/usr/bin/env python3
# ArXiv论文追踪与分析器 - 主程序

import argparse
import datetime
import logging
import os
import arxiv_http
import random
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from logging.handlers import RotatingFileHandler
from functools import partial

from announcements import BEIJING, MATH_CATEGORIES, AnnouncementPending
from daily_status import DailyStatus, scheduled
from arxiv_http import RateLimited, request
from author_store import match_authors
from cache import public_analysis_meta
from run_state import DailyProgress, recover_delivery, usable_result

from config import (
    AIConfigurationError, AITransientError, CATEGORIES, MAX_PAPERS, PAPERS_DIR,
    AI_REQUEST_TIMEOUT, ANALYSIS_REQUEST_TIMEOUT, add_metrics, start_runtime, time_remaining, runtime_metrics,
    PRIORITY_ANALYSIS_DELAY, SECONDARY_ANALYSIS_DELAY,
    PRIORITY_TOPICS, SECONDARY_TOPICS, MAX_THREADS,
    LOG_LEVEL, LOG_DIR, LOG_FILE, LOG_MAX_BYTES, LOG_BACKUP_COUNT
)
from crawler import get_recent_papers
from analyzer import (
    check_topic_relevance, analyze_paper, cached_paper_analysis, valid_analysis
)
from translator import translate_abstract_with_deepseek, valid_translation
from emailer import send_email, format_email_content
from utils import write_to_conclusion, delete_pdf, download_paper, write_pdf_analysis

from models import SimplePaper
logger = logging.getLogger(__name__)

def configure_logging():
    log_level_name = (LOG_LEVEL or "INFO").upper()
    log_level = getattr(logging, log_level_name, logging.INFO)
    handlers = [logging.StreamHandler(sys.stdout)]
    if LOG_DIR and LOG_FILE:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = LOG_DIR / LOG_FILE
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8"
        )
        handlers.append(file_handler)
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=handlers
    )

def process_single_paper_task(paper, index, total, thinking_mode=None, *, max_pages="auto"):
    """处理单篇论文的任务函数，用于多线程"""
    pdf_path = None
    try:
        time.sleep(random.uniform(0, 2))
        
        logger.info(f"正在处理论文 {index}/{total}: {paper.title}")
        
        if max_pages != "auto" and getattr(paper, "forced_authors", ()):
            # 手动指定页数且作者已锁定一级，此时没有需要模型再判断的内容。
            priority, reason = 1, "特别关注作者，手动指定页数"
            add_metrics(selection_saved=1)
        else:
            priority, reason = check_topic_relevance(paper)
        if max_pages != "auto":
            # 分类建议不能覆盖用户指定的阅读范围，补跑也要和实际读取方式一致。
            paper.reading_level = paper.reading_reason = None
        paper.classification_reason = reason
        if priority == 1:
            logger.info("重点关注论文 1%s: %s (%s)", getattr(paper, "reading_level", "") or "", paper.title, reason)
            
            cached = cached_paper_analysis(paper, max_pages, thinking_mode)
            if cached is not None:
                analysis, _, analysis_meta = cached
            else:
                if time_remaining() < ANALYSIS_REQUEST_TIMEOUT:
                    logger.warning("剩余时间不足以开始长篇导读，保留分类结果")
                    return -1, None
                pdf_path = download_paper(paper, PAPERS_DIR)
                if not pdf_path:
                    raise RuntimeError("一级 PDF 下载失败，保留原级别等待补跑")
                time.sleep(PRIORITY_ANALYSIS_DELAY)
                analysis, _, analysis_meta = analyze_paper(
                    pdf_path, paper, max_pages=max_pages, thinking_mode=thinking_mode, include_prompt_estimate=True,
                )
            if not valid_analysis(analysis):
                raise ValueError("一级导读不完整")
            # 翻译在任务中完成，避免每次写检查点时重调模型。
            paper.abstract_translation = translate_abstract_with_deepseek(paper)
            if not valid_translation(paper.abstract_translation):
                raise ValueError("一级摘要翻译失败")
            # 诊断异常可能包含请求内容，不把原始错误或凭据写入博客和恢复工件。
            public_meta = public_analysis_meta(analysis_meta)
            return 1, (paper, analysis, pdf_path, public_meta)

        elif priority == 2:
            logger.info(f"了解领域论文: {paper.title} ({reason})")
            
            time.sleep(SECONDARY_ANALYSIS_DELAY)
            translation = translate_abstract_with_deepseek(paper)
            return 2, (paper, translation)
            
        else:
            logger.info(f"不相关论文: {paper.title}")
            
            time.sleep(SECONDARY_ANALYSIS_DELAY)
            title_translation = translate_abstract_with_deepseek(paper, translate_title_only=True)
            return 0, (paper, reason, title_translation)
    except (RateLimited, AIConfigurationError, AITransientError):
        if pdf_path:
            delete_pdf(pdf_path)
        raise
    except Exception as e:
        if pdf_path:
            delete_pdf(pdf_path)
        logger.error(f"处理论文出错 {paper.title}: {str(e)}")
        return -1, None


def record_paper_result(result, priority_analyses, secondary_analyses, irrelevant_papers):
    p_type, data = result
    if not usable_result(result):
        return False
    if p_type == 1:
        # analyze_paper 内部 try-except 兜底时返回 "**分析出错**: ..." 占位字符串
        # 这种应当计为失败, 不算 completed
        priority_analyses.append(data)
        return True
    elif p_type == 2:
        secondary_analyses.append(data)
        return True
    elif p_type == 0:
        irrelevant_papers.append(data)
        return True
    return False


def build_run_meta(total_papers, completed_papers, partial_run):
    return {
        "total_papers": total_papers,
        "completed_papers": completed_papers,
        "skipped_papers": max(total_papers - completed_papers, 0),
        "partial_run": partial_run or completed_papers != total_papers,
    }


def write_batch_checkpoint(priority_analyses, secondary_analyses, irrelevant_papers, total_papers, partial_run=True):
    priority_analyses_clean = [
        (data[0], data[1], data[3] if len(data) > 3 else {})
        for data in priority_analyses
    ]
    completed_papers = len(priority_analyses) + len(secondary_analyses) + len(irrelevant_papers)
    run_meta = build_run_meta(total_papers, completed_papers, partial_run)
    return write_to_conclusion(
        priority_analyses_clean,
        secondary_analyses,
        irrelevant_papers,
        filename="arxiv_analysis_checkpoint.md",
        run_meta=run_meta,
    )

def main():
    configure_logging()
    parser = argparse.ArgumentParser(
        description="ArXiv 论文追踪与分析器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  批量模式（自动日期）:
    python src/main.py
  
  按官方公告日补跑或核对名单:
    python src/main.py --announcement-date 2026-12-22 --no-email
    python src/main.py --check-list

  按首次投稿时间检索历史:
    python src/main.py --date 20251225
    python src/main.py --date 20251220:20251225
  
  单论文分析（arXiv ID）:
    python src/main.py --arxiv 2401.12345
    python src/main.py --arxiv 2401.12345 -p all
    python src/main.py --arxiv 2401.12345 --thinking
    python src/main.py --arxiv 2401.12345 --no-thinking
  
  单PDF分析（本地文件）:
    python src/main.py --pdf ./papers/some_paper.pdf
    python src/main.py --pdf ./paper.pdf -p 20
  
  缓存管理:
    python src/main.py --cache-stats
    python src/main.py --clear-cache
    python src/main.py --clear-cache analysis
        """
    )
    
    # 批量模式参数
    date_args = parser.add_mutually_exclusive_group()
    date_args.add_argument('--date', type=str, help='按投稿时间查历史，支持 YYYY-MM-DD 或起止日期（用冒号分隔）')
    date_args.add_argument('--announcement-date', type=datetime.date.fromisoformat,
                           help='按指定公告日期运行，默认北京时间今天')
    parser.add_argument('--check-list', action='store_true', help='仅核对公告 ID、元数据和关注作者，不调用 AI、不发布')
    # 定时备用链路通过 Hermes 推送结果，避免重复发送邮件。
    parser.add_argument('--no-email', action='store_true', help='不发送邮件')
    
    # 单论文分析参数
    parser.add_argument('--arxiv', type=str, 
                       help='通过 arXiv ID 分析论文，例如 2401.12345')
    parser.add_argument('--pdf', type=str, 
                       help='直接分析本地 PDF 文件路径')
    parser.add_argument('-p', '--pages', type=str, default=None,
                        help='最大PDF提取页数，数字或 all（全部页），默认日报自动分级、单篇前 10 页')
    
    # 兼容旧参数
    parser.add_argument('--single', type=str, 
                       help='[已废弃] 请使用 --arxiv 代替')
    
    # 缓存管理
    parser.add_argument('--cache-stats', action='store_true', 
                       help='显示缓存统计信息')
    parser.add_argument('--clear-cache', type=str, nargs='?', const='all', 
                       help='清除缓存，可选类型: classification, analysis, translation, papers, all')
    
    # 高级选项
    thinking_group = parser.add_mutually_exclusive_group()
    thinking_group.add_argument(
        '--thinking',
        dest='thinking',
        action='store_true',
        help='显式启用完整分析的深度思考模式',
    )
    thinking_group.add_argument(
        '--no-thinking',
        dest='thinking',
        action='store_false',
        help='显式关闭完整分析的深度思考模式',
    )
    parser.set_defaults(thinking=None)
    
    args = parser.parse_args()
    # Actions 的分析步骤限时 48 分钟，保留余量写进度。在本地不施加时限。
    start_runtime(47 * 60 if os.getenv("TRACKER_SLOT") and os.getenv("GITHUB_ACTIONS") else None)

    # 缓存管理命令
    if args.cache_stats:
        from cache import get_cache_stats
        stats = get_cache_stats()
        print(f"📦 缓存统计:")
        print(f"   总文件数: {stats['total']}")
        print(f"   总大小: {stats['size_mb']} MB")
        print(f"   按类型:")
        for cache_type, count in stats.get('by_type', {}).items():
            print(f"     - {cache_type}: {count} 个")
        return
    
    if args.clear_cache:
        from cache import clear_cache
        cache_type = None if args.clear_cache == 'all' else args.clear_cache
        count = clear_cache(cache_type)
        type_str = args.clear_cache if args.clear_cache != 'all' else '所有'
        print(f"🗑️ 已清除 {count} 个{type_str}缓存文件")
        return

    # 解析 pages 参数
    if args.pages is None:
        max_pages = 10 if (args.arxiv or args.single or args.pdf or args.date) else "auto"
    elif args.pages.lower() == 'all':
        max_pages = None
    else:
        try:
            max_pages = int(args.pages)
            if max_pages <= 0:
                raise ValueError
        except ValueError:
            parser.error("--pages 必须是正整数或 all")

    if (args.arxiv or args.single or args.pdf) and (args.date or args.announcement_date or args.check_list):
        parser.error("单篇分析不能与日报日期或名单核对同时使用")
    if args.check_list and args.date:
        parser.error("--check-list 仅用于公告模式，请用 --announcement-date")

    # 单 PDF 分析模式（新增）
    if args.pdf:
        return analyze_local_pdf(args.pdf, max_pages=max_pages, thinking_mode=args.thinking)

    # 单论文分析模式（通过 arXiv ID）
    arxiv_id = args.arxiv or args.single  # 兼容旧参数
    if arxiv_id:
        if args.single:
            logger.warning("--single 参数已废弃，请使用 --arxiv 代替")
        return analyze_single_paper(arxiv_id, max_pages=max_pages, thinking_mode=args.thinking)

    # 批量模式
    start_time = time.time()
    logger.info("开始arXiv论文跟踪")
    logger.info(f"配置信息:")
    logger.info(f"- 搜索类别: {', '.join(CATEGORIES)}")
    if args.date:
        logger.info("历史检索上限: %d", MAX_PAPERS)
    logger.info(f"- 重点主题数量: {len(PRIORITY_TOPICS)}")
    logger.info(f"- 了解主题数量: {len(SECONDARY_TOPICS)}")
    if args.date:
        logger.info(f"- 指定日期: {args.date}")
    if args.thinking is True:
        logger.info("- 完整分析显式启用深度思考模式")
    elif args.thinking is False:
        logger.info("- 完整分析显式关闭深度思考模式")
    
    # 获取论文（支持指定日期）
    if not CATEGORIES or not set(CATEGORIES).issubset(MATH_CATEGORIES):
        parser.error("ARXIV_CATEGORIES 仅允许 math.NA、math.AP 或两者，以英文逗号分隔")
    day = None if args.date else (args.announcement_date or datetime.datetime.now(BEIJING).date())
    journal = DailyStatus(day, arxiv_http.STATE) if day and not args.check_list else None
    if not journal:
        return run_batch(args, day, max_pages, start_time, None)
    try:
        if os.getenv("TRACKER_SLOT") and scheduled(day):
            ready = recover_delivery(journal, CATEGORIES)
            if ready:
                progress, path, body, blog = ready
                return deliver_report(args, progress, path, body, journal, blog)
        return run_batch(args, day, max_pages, start_time, journal)
    except AnnouncementPending as exc:
        journal.update("WAITING_ANNOUNCEMENT", reason="not_announced", latest=exc.latest)
        logger.warning("%s", exc)
        return 1
    except RateLimited as exc:
        journal.rate_limited(exc.retry_at)
        logger.warning("限流中，下次允许访问时间 %s", journal.data["retry_after"])
        return 1
    except AIConfigurationError as exc:
        journal.update("CONFIG_ERROR", reason=exc.reason)
        logger.error("%s", exc)
        return 1
    except Exception:
        if journal.data.get("status") not in {"NEEDS_REVIEW", "DELIVERY_FAILED"}:
            stage = journal.data.get("stage")
            if stage in {"announcement", "metadata"}:
                journal.update("FETCH_FAILED", reason="fetch_failed")
            else:
                journal.update("ANALYSIS_PARTIAL", reason="processing_failed")
        raise


def _reading_summary(groups, restored):
    priority, secondary, others = groups
    stats = runtime_metrics()
    stats.update(restored=restored, secondary=len(secondary), unrelated=len(others))
    for level in "ABC":
        stats[level] = sum(getattr(row[0], "reading_level", None) == level for row in priority)
    metadata = [row[3] for row in priority if len(row) > 3 and isinstance(row[3], dict)]
    stats["images"] = sum(len(meta.get("image_pages", [])) for meta in metadata)
    stats["tables"] = sum(meta.get("table_count", 0) for meta in metadata)
    stats["text_tables"] = sum(meta.get("text_tables", 0) for meta in metadata)
    return stats


def run_batch(args, day, max_pages, start_time, journal):
    papers = get_recent_papers(CATEGORIES, MAX_PAPERS, target_date=args.date, announcement_date=day,
                               journal=journal)
    listing = getattr(papers, "listing", None)
    if papers:
        match_authors(papers)
    logger.info("已核对 %s 篇，关注作者命中 %d 篇，强制一级 %d 篇", len(papers),
                sum(bool(p.tracked_authors) for p in papers), sum(bool(p.forced_authors) for p in papers))
    if args.check_list:
        logger.info("仅核对名单，不下载 PDF、不调用 AI、不投递")
        return 0
    
    if not papers:
        if journal:
            if not scheduled(day):
                journal.update("NOT_SCHEDULED", stage="calendar", reason="")
            elif listing and listing["counts"] == dict.fromkeys(CATEGORIES, 0) and listing["expected"] == 0:
                journal.update("EMPTY_CONFIRMED", stage="done", reason="", expected_papers=0)
            else:
                journal.update("FETCH_FAILED", stage="announcement", reason="unconfirmed_empty")
                return 1
        logger.info("所选时间段没有找到论文。退出。")
        return
    
    # 处理每篇论文
    priority_analyses = []  # 重点关注论文的完整分析
    secondary_analyses = [] # 了解领域论文的摘要翻译
    irrelevant_papers = []  # 不相关论文的基本信息
    
    logger.info(f"使用 {MAX_THREADS} 个线程并行处理论文...")

    groups = priority_analyses, secondary_analyses, irrelevant_papers
    progress = DailyProgress(papers, max_pages, args.thinking) if listing else None
    if progress and journal:
        journal.update("IN_PROGRESS", stage="analysis", reason="", expected_papers=len(papers),
                       fetched_papers=len(papers), analyzed_papers=0)
    remaining = []
    for index, paper in enumerate(papers, 1):
        restored = progress.restore(paper) if progress else None
        if not restored or not record_paper_result(restored, *groups):
            remaining.append((index, paper))
    completed_papers = len(papers) - len(remaining)
    if progress and journal:
        journal.update(analyzed_papers=completed_papers)
    logger.info("恢复 %d 篇，待处理 %d 篇", completed_papers, len(remaining))

    executor = ThreadPoolExecutor(max_workers=MAX_THREADS)
    pending = {}
    paper_iter = iter(remaining)
    worker = process_single_paper_task if max_pages == "auto" else partial(process_single_paper_task, max_pages=max_pages)
    paused = False
    stop_error = None

    def submit_next_paper():
        if paused or time_remaining() < AI_REQUEST_TIMEOUT:
            return False
        try:
            index, paper = next(paper_iter)
        except StopIteration:
            return False
        future = executor.submit(worker, paper, index, len(papers), args.thinking)
        pending[future] = (index, paper)
        return True

    try:
        for _ in range(MAX_THREADS):
            if not submit_next_paper():
                break

        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            if not done:
                continue

            for future in done:
                index, paper = pending.pop(future)
                try:
                    result = future.result()
                    if record_paper_result(result, *groups):
                        completed_papers += 1
                        if progress:
                            progress.save(result)
                            if journal:
                                journal.update(analyzed_papers=completed_papers)
                    else:
                        logger.error("保留待办 %s，分类或分析未完成", paper.get_short_id())
                    try:
                        write_batch_checkpoint(
                            priority_analyses,
                            secondary_analyses,
                            irrelevant_papers,
                            len(papers),
                            partial_run=True,
                        )
                    except Exception as checkpoint_error:
                        logger.error(f"写入检查点失败: {str(checkpoint_error)}")
                    logger.info(f"已完成并写入检查点: {completed_papers}/{len(papers)}")
                except AIConfigurationError as exc:
                    paused = True
                    stop_error = exc
                except AITransientError as exc:
                    # 共享的模型持续限流时，停止提交新请求。已提交任务仍可保存其完成的阶段。
                    paused = True
                    logger.warning("暂停本轮模型分析，未完成论文留待补跑 (%s)", exc)
                except RateLimited as exc:
                    if stop_error is None:
                        stop_error = exc
                    # 剩余任务留到下次重跑，以免每个线程依次等待相同冷却。
                    paused = True
                    logger.warning("arXiv 仍在限流，最早重试时间 %s",
                                   datetime.datetime.fromtimestamp(exc.retry_at, BEIJING))
                except Exception as e:
                    logger.error(f"获取线程执行结果出错 {paper.title}: {str(e)}")

                submit_next_paper()
    finally:
        if hasattr(executor, "shutdown"):
            executor.shutdown(wait=True, cancel_futures=True)
        # 提取 PDF 路径列表，用于最后清理
        pdf_paths_to_clean = [row[2] for row in priority_analyses if row[2]]
        # 所有操作完成后，最后清理 PDF 文件
        for pdf_path in pdf_paths_to_clean:
            delete_pdf(pdf_path)

    priority_count = len(priority_analyses)
    secondary_count = len(secondary_analyses)
    irrelevant_count = len(irrelevant_papers)
    stats = _reading_summary(groups, len(papers) - len(remaining))
    logger.info("阅读统计 %s", stats)
    if journal and progress:
        journal.update(reading_stats=stats)
    logger.info(f"处理完成 - 重点关注: {priority_count}篇, 了解领域: {secondary_count}篇, 不相关: {irrelevant_count}篇")
    
    partial_run = completed_papers != len(papers)
    if stop_error:
        raise stop_error
    if partial_run:
        if progress and journal:
            journal.update("ANALYSIS_PARTIAL", reason="processing_failed", analyzed_papers=completed_papers)
        logger.error("仅完成 %d/%d 篇，禁止发布。下次运行将恢复已保存进度。", completed_papers, len(papers))
        return 1

    # 并行完成顺序不稳定，统一按公告顺序排列，补跑后的文章次序不变。
    order = {p.get_short_id(): i for i, p in enumerate(papers)}
    for group in groups:
        group.sort(key=lambda row: order[row[0].get_short_id()])
    # Python 稳定排序保留每一级内的原始公告顺序，恢复任务与新任务使用同一规则。
    priority_analyses.sort(key=lambda row: getattr(row[0], "reading_level", None) or "Z")

    # 转换数据格式：去掉 pdf_path，保持 (paper, analysis) 格式用于后续处理
    priority_analyses_clean = [(data[0], data[1], data[3] if len(data) > 3 else {}) for data in priority_analyses]
    
    # 将分析结果写入带时间戳的.md文件
    run_meta = build_run_meta(len(papers), completed_papers, partial_run)
    if progress:
        if journal:
            journal.update(stage="render")
        run_meta.update(report_date=progress.day, announcement_sha256=listing["sha256"],
                        counts=listing["counts"], generated_at=progress.generated_at())
    result_file = write_to_conclusion(
        priority_analyses_clean,
        secondary_analyses,
        irrelevant_papers,
        filename=progress.filename + ".partial" if progress else None,
        run_meta=run_meta,
    )
    if progress:
        result_file = progress.finalize(result_file, groups)

    body = format_email_content(priority_analyses_clean, secondary_analyses, irrelevant_papers, run_meta=run_meta)
    if journal and progress:
        journal.record_report(result_file, progress.signature, body)
    blog = "pending" if os.getenv("TRACKER_SLOT") and os.getenv("REPORT_TARGET_REPOSITORY") else "disabled"
    if deliver_report(args, progress, result_file, body, journal if progress else None, blog):
        return 1

    end_time = time.time()
    duration = end_time - start_time
    logger.info(f"ArXiv论文追踪和分析完成，总耗时: {duration:.2f}秒")
    logger.info(f"结果已保存至 {result_file.absolute()}")


def deliver_report(args, progress, result_file, body, journal, blog):
    # 发送邮件，包含附件
    try:
        if args.no_email:
            logger.info("按配置跳过邮件发送")
            email = "disabled"
        elif progress and progress.email_status() == "sent":
            logger.info("本公告日邮件已发送，跳过重复投递")
            email = "sent"
        else:
            if progress:
                progress.mark_email("sending")
                if journal:
                    journal.update(email_status="sending")
            success = send_email(body, attachment_path=result_file, report_date=progress.day if progress else None)
            email = {True: "sent", False: "failed", None: "disabled"}[success]
            if progress:
                progress.mark_email(email)
    except Exception:
        if journal:
            journal.delivery_result("unknown", blog)
        raise
    if journal:
        journal.delivery_result(email, blog)
    if email == "failed":
        logger.error("邮件发送失败，正式报告仍可用于单独补发")
        return 1
    return 0


def fetch_paper_by_id(arxiv_id):
    """通过 arXiv API 获取单篇论文条目并返回 SimplePaper 对象或 None"""
    import feedparser
    response = request({"id_list": arxiv_id}, timeout=30)
    feed = feedparser.parse(response.content)
    if feed.bozo or len(feed.entries) != 1:
        logger.error("未能唯一获取 arXiv 论文 %s", arxiv_id)
        return None
    return SimplePaper(feed.entries[0])


def analyze_single_paper(arxiv_id, max_pages=10, thinking_mode=None):
    """通过 arXiv ID 分析论文：获取元数据、下载PDF、调用AI分析并写入结果。"""
    start_time = time.time()
    mode_str = " (深度思考模式)" if thinking_mode is True else ""
    logger.info(f"开始单论文分析{mode_str}: {arxiv_id}")

    paper = fetch_paper_by_id(arxiv_id)
    if not paper:
        logger.error(f"未能获取到 arXiv 论文: {arxiv_id}")
        return 1

    pdf_path = download_paper(paper, PAPERS_DIR)
    if not pdf_path:
        logger.error("PDF 下载失败，终止分析")
        return 1

    try:
        analysis, usage, analysis_meta = analyze_paper(
            pdf_path,
            paper,
            max_pages=max_pages,
            use_cache=False,
            thinking_mode=thinking_mode,
            include_prompt_estimate=True,
        )
        if not valid_analysis(analysis):
            logger.error("单篇分析失败或不完整，未写出成品")
            return 1
        safe_id = arxiv_id.replace('/', '_')
        now = datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        custom_filename = f"arxiv_{safe_id}_{now}.md"
        from utils import write_single_analysis
        result_file = write_single_analysis(
            paper,
            analysis,
            filename=custom_filename,
            usage=usage,
            analysis_meta=analysis_meta,
            thinking_mode=thinking_mode,
        )

        end_time = time.time()
        duration = end_time - start_time
        logger.info(f"单论文分析完成，总耗时: {duration:.2f}秒，结果保存至: {result_file}")
    finally:
        delete_pdf(pdf_path)


def analyze_local_pdf(pdf_path, max_pages=10, thinking_mode=None):
    """直接分析本地 PDF 文件，不依赖 arXiv 元数据"""
    from pathlib import Path
    from analyzer import analyze_pdf_only
    
    start_time = time.time()
    pdf_path = Path(pdf_path)
    
    if not pdf_path.exists():
        logger.error(f"PDF 文件不存在: {pdf_path}")
        return 1
    
    mode_str = " (深度思考模式)" if thinking_mode is True else ""
    logger.info(f"开始分析本地 PDF{mode_str}: {pdf_path}")
    
    analysis, usage, analysis_meta = analyze_pdf_only(
        str(pdf_path),
        max_pages=max_pages,
        use_cache=False,
        thinking_mode=thinking_mode,
        include_prompt_estimate=True,
    )
    if not valid_analysis(analysis):
        logger.error("本地 PDF 分析失败或不完整，未写出成品")
        return 1

    now = datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    output_filename = f"pdf_{pdf_path.stem}_{now}.md"
    output_path = write_pdf_analysis(
        pdf_path,
        analysis,
        filename=output_filename,
        usage=usage,
        analysis_meta=analysis_meta,
        thinking_mode=thinking_mode,
    )
    
    end_time = time.time()
    duration = end_time - start_time
    logger.info(f"PDF 分析完成，总耗时: {duration:.2f}秒")
    logger.info(f"结果保存至: {output_path.absolute()}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        logger.error("本次任务未完成 (%s): %s", type(exc).__name__, exc)
        sys.exit(1)
