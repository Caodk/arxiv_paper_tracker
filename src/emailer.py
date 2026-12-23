# emailer.py - 发送邮件模块

import datetime
import html as html_mod
import logging
import re
from mail_transport import DeliveryUnknown, deliver
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from jinja2 import Template

from analyzer import extract_analysis_title, render_analysis_body, pdf_scope
from author_store import author_label
from utils import _extract_abstract_translation, _resolve_priority_title
from translator import _MATH_FRAGMENT_RE


def _esc(text):
    """Escape HTML special characters in user-controlled content for Markdown-to-HTML conversion."""
    return html_mod.escape(str(text), quote=False)
from config import (
    SMTP_SERVER, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, 
    EMAIL_FROM, EMAIL_TO, EMAIL_SUBJECT_PREFIX, RESULTS_DIR
)

logger = logging.getLogger(__name__)

def _extract_translation_title(text: str) -> str:
    return extract_analysis_title(text, "").strip()


def _split_priority_entry(entry):
    if len(entry) >= 3 and isinstance(entry[2], dict):
        return entry[0], entry[1], entry[2]
    return entry[0], entry[1], {}


def _format_analysis_audit_comment(analysis_meta):
    if not analysis_meta:
        return ""
    lines = [
        f"provider: {analysis_meta.get('provider', 'unknown')}",
        f"model: {analysis_meta.get('effective_model', 'unknown')}",
        f"thinking_applied: {bool(analysis_meta.get('thinking_applied'))}",
        f"fallback_used: {bool(analysis_meta.get('fallback_used'))}",
        f"reasoning_content_present: {bool(analysis_meta.get('reasoning_content_present'))}",
        f"structured_output_validated: {bool(analysis_meta.get('structured_output_validated'))}",
    ]
    return "<!-- analysis_audit\n" + "\n".join(lines) + "\n-->\n\n"

def format_email_content(priority_analyses, secondary_analyses, irrelevant_papers=None, run_meta=None):
    """格式化邮件内容，包含三种类型的论文"""
    run_meta = run_meta or {}
    today = run_meta.get("report_date") or datetime.datetime.now().strftime('%Y-%m-%d')
    
    content = f"## arXiv论文分析报告 ({today})\n\n"
    if run_meta:
        status = "部分完成" if run_meta.get("partial_run") else "完成"
        content += f"**运行状态**: {status}\n"
        if run_meta.get("total_papers") is not None:
            content += f"**计划处理论文数量**: {run_meta.get('total_papers')} 篇\n"
        if run_meta.get("completed_papers") is not None:
            content += f"**已完成论文数量**: {run_meta.get('completed_papers')} 篇\n"
        if run_meta.get("skipped_papers") is not None:
            content += f"**未完成论文数量**: {run_meta.get('skipped_papers')} 篇\n"
        content += "\n"
    content += f"**重点关注论文**: {len(priority_analyses)} 篇\n"
    content += f"**了解领域论文**: {len(secondary_analyses)} 篇\n"
    if irrelevant_papers:
        content += f"**不相关论文**: {len(irrelevant_papers)} 篇\n"
    content += "\n"
    
    # 重点关注论文
    if priority_analyses:
        content += "### 🔥 重点关注论文（完整分析）\n\n"
        for i, entry in enumerate(priority_analyses, 1):
            paper, analysis, analysis_meta = _split_priority_entry(entry)
            author_names = [_esc(author.name) for author in paper.authors]
            chinese_title = _resolve_priority_title(paper.title, analysis, getattr(paper, "abstract_translation", ""))
            analysis_body = render_analysis_body(analysis)
            esc_title = _esc(paper.title)

            content += f"#### {i}. {_esc(chinese_title) if chinese_title else esc_title}\n"
            if chinese_title and chinese_title != paper.title:
                content += f"**{esc_title}**\n\n"

            content += f"**作者**: {', '.join(author_names)}\n"
            if author_label(paper):
                content += f"**⭐ 关注作者**: {_esc(author_label(paper))}\n"
            if pdf_scope(analysis_meta):
                content += f"**PDF 实读页**: {_esc(pdf_scope(analysis_meta))}\n"
            content += f"**类别**: {', '.join(_esc(c) for c in paper.categories)}\n"
            content += f"**首次投稿日**: {paper.published.strftime('%Y-%m-%d')}\n"
            content += f"**链接**: {paper.entry_id}\n\n"
            abstract = _extract_abstract_translation(getattr(paper, "abstract_translation", ""))
            if abstract:
                content += f"**摘要翻译**: {_esc(abstract)}\n\n"
            content += _format_analysis_audit_comment(analysis_meta)
            content += f"{_esc(analysis_body)}\n\n"
            content += "---\n\n"

    # 了解领域论文
    if secondary_analyses:
        content += "### 📖 了解领域论文（摘要翻译）\n\n"
        for i, (paper, translation) in enumerate(secondary_analyses, 1):
            author_names = [_esc(author.name) for author in paper.authors]
            chinese_title = _extract_translation_title(translation)
            esc_title = _esc(paper.title)

            content += f"#### {i}. {_esc(chinese_title) if chinese_title else esc_title}\n"
            if chinese_title:
                content += f"**{esc_title}**\n\n"

            content += f"**作者**: {', '.join(author_names)}\n"
            if author_label(paper):
                content += f"**⭐ 关注作者**: {_esc(author_label(paper))}\n"
            content += f"**类别**: {', '.join(_esc(c) for c in paper.categories)}\n"
            content += f"**首次投稿日**: {paper.published.strftime('%Y-%m-%d')}\n"
            content += f"**链接**: {paper.entry_id}\n\n"
            content += f"**摘要翻译**: {_esc(_extract_abstract_translation(translation))}\n\n"
            content += "---\n\n"

    # 不相关论文
    if irrelevant_papers:
        content += "### 📋 不相关论文（基本信息）\n\n"
        for i, (paper, reason, title_translation) in enumerate(irrelevant_papers, 1):
            author_names = [_esc(author.name) for author in paper.authors]
            chinese_title = _extract_translation_title(title_translation)
            esc_title = _esc(paper.title)

            content += f"#### {i}. {_esc(chinese_title) if chinese_title else esc_title}\n"
            if chinese_title:
                content += f"**{esc_title}**\n\n"

            content += f"**作者**: {', '.join(author_names)}\n"
            if author_label(paper):
                content += f"**⭐ 关注作者**: {_esc(author_label(paper))}\n"
            content += f"**类别**: {', '.join(_esc(c) for c in paper.categories)}\n"
            content += f"**首次投稿日**: {paper.published.strftime('%Y-%m-%d')}\n"
            content += f"**链接**: {paper.entry_id}\n\n"
            content += f"**摘要**: {_esc(paper.summary)}\n\n"
            content += "---\n\n"
    
    return content

def send_email(content, attachment_path=None, report_date=None):
    """发送邮件，支持QQ邮箱，改进错误处理，优化字体样式，支持附件"""
    if not any((SMTP_SERVER, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO)):
        logger.info("未配置邮件，跳过发送")
        return None
    if not all([SMTP_SERVER, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO]):
        logger.error("邮件配置不完整，跳过发送邮件")
        return False
    if attachment_path and not attachment_path.is_file():
        logger.error("缺少报告附件，停止发送")
        return False

    try:
        # 创建邮件容器，支持附件
        msg = MIMEMultipart('mixed')
        msg['From'] = EMAIL_FROM
        msg['To'] = ", ".join(EMAIL_TO)
        msg['Subject'] = f"{EMAIL_SUBJECT_PREFIX} - {report_date or datetime.datetime.now().strftime('%Y-%m-%d')}"

        # 创建邮件正文部分
        body_part = MIMEMultipart('alternative')
        
        # 转换Markdown为HTML，使用更小的字体
        # HTML 替换只处理公式外的正文，保留公式中的星号、链接样式字符串和不等号。
        formulas = []
        marker = "ARXIVEMAILMATH"
        while marker in content:
            marker += "X"

        def hold(match):
            formulas.append(match.group())
            return f"{marker}{len(formulas) - 1}END"

        html_content = _MATH_FRAGMENT_RE.sub(hold, content)
        
        # 转换标题
        # 一次匹配整行，避免 ## 先吞掉四级小标题的后两个井号。
        def heading(match):
            depth = len(match[1]) - 1
            return f"<h{depth}>{match[2]}</h{depth}>"

        html_content = re.sub(r"^(#{2,4})[ \t]+(.+)$", heading, html_content, flags=re.M)
        
        # 处理加粗文本
        html_content = re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', html_content)
        
        # 处理链接 (如果有的话)
        html_content = re.sub(r'https?://[^\s<>"]+', r'<a href="\g<0>" style="color: #3498db; text-decoration: none; word-break: break-all;">\g<0></a>', html_content)
        
        # 转换换行
        html_content = html_content.replace('\n\n', '</p><p>')
        html_content = html_content.replace('\n', '<br>')
        
        # 处理分隔线
        html_content = html_content.replace('---', '<hr style="border: none; border-top: 1px solid #eee; margin: 15px 0;">')
        
        # 包装段落
        html_content = f'<p>{html_content}</p>'
        
        # 清理多余的段落标签
        html_content = html_content.replace('<p></p>', '')
        html_content = html_content.replace('<p><hr', '<hr')
        html_content = html_content.replace('></p>', '>')
        html_content = html_content.replace('<p><h1>', '<h1>')
        html_content = html_content.replace('</h1></p>', '</h1>')
        html_content = html_content.replace('<p><h2>', '<h2>')
        html_content = html_content.replace('</h2></p>', '</h2>')
        html_content = html_content.replace('<p><h3>', '<h3>')
        html_content = html_content.replace('</h3></p>', '</h3>')
        
        # 为翻译内容添加特殊样式
        html_content = html_content.replace('<strong>中文标题</strong>:', '<strong style="color: #e74c3c; font-size: 14px;">中文标题</strong>:')
        html_content = html_content.replace('<strong>摘要翻译</strong>:', '<strong style="color: #e74c3c; font-size: 14px;">摘要翻译</strong>:')
        html_content = re.sub(marker + r"(\d+)END", lambda m: (
            '<span style="white-space:pre-wrap">' + formulas[int(m[1])] + '</span>'
        ), html_content)

        # 创建完整的HTML文档
        final_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
            font-size: 13px;
            line-height: 1.4;
            color: #333;
            max-width: 800px;
            margin: 0 auto;
            padding: 15px;
            background-color: #f8f9fa;
        }}
        .container {{
            background-color: white;
            padding: 20px;
            border-radius: 6px;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }}
        h1 {{
            font-size: 18px;
            color: #2c3e50;
            margin: 0 0 12px 0;
            padding-bottom: 6px;
            border-bottom: 2px solid #3498db;
        }}
        h2 {{
            font-size: 16px;
            color: #34495e;
            margin: 16px 0 8px 0;
            padding-bottom: 4px;
            border-bottom: 1px solid #eee;
        }}
        h3 {{
            font-size: 14px;
            color: #2980b9;
            margin: 12px 0 6px 0;
        }}
        p {{
            margin: 6px 0;
            font-size: 13px;
        }}
        strong {{
            color: #2c3e50;
            font-weight: 600;
        }}
        a {{
            color: #3498db;
            text-decoration: none;
        }}
        a:hover {{
            text-decoration: underline;
        }}
        /* 翻译内容特殊样式 */
        .translation-content {{
            font-size: 14px;
            line-height: 1.5;
        }}
    </style>
</head>
<body>
    <div class="container">
        {html_content}
    </div>
</body>
</html>
        """
        
        # 添加文本和HTML版本到正文部分
        part1 = MIMEText(content, 'plain', 'utf-8')
        part2 = MIMEText(final_html, 'html', 'utf-8')
        body_part.attach(part1)
        body_part.attach(part2)
        
        # 将正文部分添加到主邮件
        msg.attach(body_part)
        
        # 添加附件
        if attachment_path and attachment_path.exists():
            try:
                from email.mime.application import MIMEApplication
                
                with open(attachment_path, 'rb') as f:
                    attach = MIMEApplication(f.read(), _subtype='octet-stream')
                    attach.add_header('Content-Disposition', 'attachment', 
                                    filename=f'{attachment_path.name}')
                    msg.attach(attach)
                    logger.info(f"已添加附件: {attachment_path.name}")
            except Exception as e:
                logger.error("添加附件失败: %s", type(e).__name__)
                return False

        deliver(msg, SMTP_SERVER, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO)
        attachment_info = f" (包含附件: {attachment_path.name})" if attachment_path and attachment_path.exists() else ""
        logger.info("邮件发送成功%s", attachment_info)
        return True
        
    except DeliveryUnknown:
        raise
    except Exception as e:
        logger.error("发送邮件失败: %s", type(e).__name__)
        # 如果是我们已知的无害错误，但邮件可能已经发送
        # 连接中断是否可能已送达，由共用的 SMTP 投递函数判断。
        # 提供更详细的错误信息
        # 只记异常类型和消息, 不打印完整 traceback 是为了避免 SMTP 凭据等敏感信息落盘
        logger.error("详细错误信息 (类型=%s)", type(e).__name__)
        return False
