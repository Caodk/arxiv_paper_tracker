# models.py - 数据模型

import datetime
from urllib.parse import urlsplit

from arxiv_http import request


def versioned_id(value):
    # 老式编号如 math/0301234 也包含斜线，不能只截取最后一段。
    path = urlsplit(value).path
    return path.split('/abs/', 1)[-1].strip('/')


class SimpleAuthor:
    def __init__(self, name):
        self.name = name

class SimplePaper:
    def __init__(self, entry):
        self.title = entry.title
        self.authors = [SimpleAuthor(author.name) for author in entry.authors]
        self.published = datetime.datetime.fromisoformat(entry.published.replace('Z', '+00:00'))
        if self.published.tzinfo is None:
            raise ValueError('arXiv 元数据缺少投稿时区')
        self.published = self.published.astimezone(datetime.timezone.utc)
        self.categories = [tag.term for tag in entry.tags]
        self.entry_id = entry.id
        self.summary = entry.summary
        self.comment = getattr(entry, "arxiv_comment", None) or getattr(entry, "comment", None) or getattr(entry, "comments", None) or ""
        self.arxiv_comment = self.comment
        self.reading_level = None
        self.reading_reason = None
        self.forced_reading_level = None

    def get_short_id(self):
        return versioned_id(self.entry_id)

    def download_pdf(self, filename):
        # 固定 HTTPS 来源，避免 API 旧式 http 链接超时，并与元数据请求共用冷却。
        response = request(url=f"https://arxiv.org/pdf/{self.get_short_id()}", timeout=60)
        with open(filename, 'wb') as f:
            f.write(response.content)
