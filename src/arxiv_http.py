"""普通日报与备用入口共用 arXiv 串行访问、退避和跨进程冷却。"""
import datetime as dt
from email.utils import parsedate_to_datetime
import logging
from pathlib import Path
import time

import requests
from filelock import FileLock

logger = logging.getLogger(__name__)
STATE = Path('.tracker-state')
API = 'https://export.arxiv.org/api/query'
RETRY_STATUSES = {429, 500, 502, 503, 504}


class RateLimited(RuntimeError):
    """交给下一调度时段重试，不在当前进程等待或发送告警。"""
    def __init__(self, retry_at):
        super().__init__('arXiv HTTP 429')
        self.retry_at = retry_at


def retry_delay(response, attempt, minimum=60):
    """限流需要分钟级冷却；优先遵守服务端给出的恢复时间。"""
    delay = min(minimum * (2 ** attempt), 600)
    value = response.headers.get('Retry-After') if response is not None else None
    if value:
        try:
            delay = max(delay, float(value))
        except (ValueError, TypeError):
            try:
                delay = max(delay, (parsedate_to_datetime(value) - dt.datetime.now(dt.timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError, AttributeError):
                pass
    return delay


def request(params=None, url=None, *, state=None, attempts=4, timeout=60, defer=False):
    """同一工作区由一个请求持锁直至下载完成。长冷却交给下一次运行。"""
    state = Path(state) if state is not None else STATE
    state.mkdir(parents=True, exist_ok=True)
    with FileLock(str(state / 'api.lock')):
        last_start = state / 'api-last-start'
        cooldown = state / 'api-retry-after'
        for attempt in range(attempts):
            retry_at = float(cooldown.read_text()) if cooldown.exists() else 0
            now = time.time()
            if retry_at > now and (defer or retry_at - now > 300):
                raise RateLimited(retry_at)
            previous = float(last_start.read_text()) if last_start.exists() else 0
            wait = max(previous + 3.1, retry_at) - now
            if wait > 0:
                time.sleep(wait)
            last_start.write_text(str(time.time()))
            response = None
            try:
                response = requests.get(url or API, params=params, timeout=timeout)
                if response.status_code == 200:
                    return response
                if response.status_code == 429:
                    retry_at = time.time() + retry_delay(response, attempt)
                    # 服务端冷却期是全局限制，跨报告日期也必须遵守。
                    cooldown.write_text(str(retry_at))
                    if defer or attempt + 1 == attempts:
                        raise RateLimited(retry_at)
                    logger.warning('arXiv 429，等待冷却后重试（%d/%d）', attempt + 1, attempts)
                    continue
                response.raise_for_status()
                raise requests.HTTPError(f'arXiv 意外响应 HTTP {response.status_code}', response=response)
            except requests.RequestException as exc:
                if response is not None and response.status_code not in RETRY_STATUSES:
                    raise
                if attempt + 1 == attempts:
                    raise RuntimeError(f'arXiv 请求 {attempts} 次仍失败，保留待办') from exc
                delay = retry_delay(response, attempt)
                logger.warning('arXiv 请求失败（%s），第 %d/%d 次，等待 %.0f 秒',
                               response.status_code if response is not None else type(exc).__name__,
                               attempt + 1, attempts, delay)
                time.sleep(delay)
    raise ValueError('请求尝试次数必须为正数')
