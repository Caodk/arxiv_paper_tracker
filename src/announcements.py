"""以公告日 ID 清单确定日报范围，不用首次提交时间推测公告归属。"""
import datetime as dt
from html.parser import HTMLParser
import hashlib
import json
from pathlib import Path
import re
import logging
import os
import time
from functools import partial

import feedparser

import arxiv_http
from daily_status import scheduled
from models import SimplePaper, versioned_id

logger = logging.getLogger(__name__)
MATH_CATEGORIES = ('math.NA', 'math.AP')
BEIJING = dt.timezone(dt.timedelta(hours=8))



class AnnouncementPending(RuntimeError):
    """官方列表已返回，但当天公告还不可用。"""

    def __init__(self, day, latest):
        self.latest = latest
        super().__init__(f'{day} 的官方公告还未出现在列表中（最新公告日 {latest}）')


def short_id(value):
    return re.sub(r'v\d+$', '', versioned_id(value))


class ListingParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.heading = self.buffer = ''
        self.days = {}

    def handle_starttag(self, tag, attrs):
        if tag == 'h3':
            self.active = True
            self.buffer = ''
        if tag == 'a' and self.heading in self.days:
            href = dict(attrs).get('href', '')
            if href.startswith('/abs/'):
                self.days[self.heading]['ids'].append(short_id(href))

    def handle_data(self, text):
        if self.active:
            self.buffer += text

    def handle_endtag(self, tag):
        if tag == 'h3':
            self.active = False
            self.heading = ' '.join(self.buffer.split())
            match = re.match(r'\w+, (\d+ \w+ \d+) \(showing (?:first )?\d+(?:[-–]\d+)? of (\d+) entr(?:y|ies)', self.heading)
            if match:
                if self.heading in self.days:
                    raise ValueError('官方列表出现重复公告标题')
                self.days[self.heading] = {'date': dt.datetime.strptime(match[1], '%d %b %Y').date().isoformat(),
                                           'expected': int(match[2]), 'ids': []}


def parse_listing(html, day, category='math.AP'):
    parser = ListingParser()
    parser.feed(html)
    matches = [v for v in parser.days.values() if v['date'] == str(day)]
    latest = max((v['date'] for v in parser.days.values()), default=None)
    if latest and str(day) > latest:
        raise AnnouncementPending(day, latest)
    if len(matches) != 1:
        raise ValueError('官方列表中没有唯一的目标公告日，不能回退到提交时间猜测')
    result = matches[0]
    if len(result['ids']) != result['expected'] or len(set(result['ids'])) != result['expected']:
        raise ValueError('官方列表分页不全或 ID 重复，禁止生成完成标记')
    result['sha256'] = hashlib.sha256('\n'.join(sorted(result['ids'])).encode()).hexdigest()
    result['category'] = category
    result['source'] = f'https://arxiv.org/list/{category}/recent?show=2000'
    return result


def _storage(state, fetch):
    # 旧服务器入口使用自己的目录与运行锁。正常日报显式传入 state，绝不导入服务器配置。
    if state is None and fetch is None and os.name == 'posix':
        import daily_backup as backup
        return backup.STATE, backup.api_response
    state = Path(state or arxiv_http.STATE)
    return state, fetch or partial(arxiv_http.request, state=state)


def _digest(ids):
    return hashlib.sha256('\n'.join(sorted(ids)).encode()).hexdigest()


def manifest(day, category='math.AP', *, state=None, fetch=None):
    state, fetch = _storage(state, fetch)
    if category not in MATH_CATEGORIES:
        raise ValueError(f'未支持的数学公告类别 {category}')
    # 原服务器的 math.AP 入口仍可复用旧日期文件，避免破坏每日完成检查。
    name = f'{day}.json' if category == 'math.AP' else f'{day}-{category}.json'
    path = state / 'announcements' / name
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            ids = data['ids']
            if (data['date'] == str(day) and data.get('category', 'math.AP') == category
                    and len(ids) == len(set(ids)) == data['expected'] and data['sha256'] == _digest(ids)):
                return data
        except (ValueError, KeyError, TypeError):
            logger.warning('公告缓存无效，重新获取 %s %s', day, category)
    # 与 Atom API 共用连接锁、速率间隔和 429 冷却规则。
    response = fetch({'show': 2000}, url=f'https://arxiv.org/list/{category}/recent')
    result = parse_listing(response.content.decode('utf-8'), day, category)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)
    return result


def merged_manifest(day, categories, *, state=None, fetch=None, journal=None):
    """先对每份清单独立校验，保留跨列来源，再合并 ID。"""
    state = Path(state or arxiv_http.STATE)
    sources, counts = {}, {}
    for category in dict.fromkeys(categories):
        for attempt in range(3):
            try:
                data = manifest(day, category, state=state, fetch=fetch)
                break
            except AnnouncementPending:
                if attempt == 2:
                    raise
                logger.info('%s 的 %s 公告尚未更新，等待后重试', day, category)
                time.sleep(60 * (attempt + 1))
        counts[category] = data['expected']
        if journal:
            journal.category(counts)
        for aid in data['ids']:
            sources.setdefault(aid, []).append(category)
    if not counts:
        raise ValueError('必须至少选择一个数学公告分类')
    logger.info('%s 公告 %s，合并 %d 篇，跨列 %d 篇', day, counts, len(sources),
                sum(counts.values()) - len(sources))
    return {'date': str(day), 'counts': counts, 'sources': sources, 'expected': len(sources),
            'ids': list(sources), 'sha256': _digest(sources)}


def _parse_batch(content, ids, *, require_metadata=False):
    feed = feedparser.parse(content)
    by_id = {short_id(e.id): e for e in feed.entries}
    if feed.bozo or len(feed.entries) != len(ids) or set(by_id) != set(ids):
        raise ValueError('API 按 ID 补取结果不全或重复，不能将部分元数据当成完整日报')
    if require_metadata:
        # ID 齐全仍可能丢失摘要或投稿时间。写入缓存前校验，避免重跑时反复读取坏批次。
        for uid, entry in by_id.items():
            paper = SimplePaper(entry)
            if not (paper.title.strip() and paper.summary.strip() and paper.authors
                    and all(author.name.strip() for author in paper.authors) and paper.categories):
                raise ValueError(f'论文 {uid} 缺少日报必需的元数据')
    return by_id


def entries_for(data, *, state=None, fetch=None, journal=None):
    state, fetch = _storage(state, fetch)
    # 旧服务器也有只核对 ID 的入口。普通日报需要可直接供分析的完整元数据。
    parse = partial(_parse_batch, require_metadata='sources' in data)
    found = {}
    for offset in range(0, len(data['ids']), 100):
        ids = data['ids'][offset:offset + 100]
        # 相同日期调整分类或顺序时，不能把另一批 ID 的元数据当作本批。
        path = state / 'announcements' / f"{data['date']}-{offset}-{_digest(ids)}.xml"
        if path.exists():
            try:
                found.update(parse(path.read_bytes(), ids))
                if journal:
                    journal.update(fetched_papers=len(found))
                continue
            except (ValueError, AttributeError):
                logger.warning('忽略不完整的元数据缓存 %s', path.name)
        for attempt in range(3):
            content = fetch({'id_list': ','.join(ids), 'max_results': len(ids)}).content
            try:
                by_id = parse(content, ids)
                break
            except (ValueError, AttributeError):
                if attempt == 2:
                    raise
                time.sleep(10 * (attempt + 1))
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_bytes(content)
        temporary.replace(path)
        found.update(by_id)
        if journal:
            journal.update(fetched_papers=len(found))
    return [found[i] for i in data['ids']]


class AnnouncementPapers(list):
    """保持原有论文列表接口，同时携带独立于处理结果的公告清单。"""

    def __init__(self, listing, entries):
        super().__init__(SimplePaper(entry) for entry in entries)
        self.listing = listing
        for paper in self:
            paper.announcement_categories = listing['sources'][short_id(paper.entry_id)]


def announced_papers(day, categories, *, state=None, fetch=None, journal=None):
    state = Path(state or arxiv_http.STATE)
    if not scheduled(day):
        logger.info('%s 周末或官方停刊，跳过当日日报', day)
        return []
    if journal:
        journal.start_listing()
    listing = merged_manifest(day, categories, state=state, fetch=fetch, journal=journal)
    if journal:
        journal.listing(listing)
    entries = entries_for(listing, state=state, fetch=fetch, journal=journal)
    return AnnouncementPapers(listing, entries)


def report_ids(text):
    return [short_id(i) for i in re.findall(r'^\*\*arXiv ID\*\*:\s*(\S+)', text, re.M)]


def verify(text, data):
    ids = report_ids(text)
    return len(ids) == data['expected'] and len(set(ids)) == len(ids) and set(ids) == set(data['ids'])
