"""回放已核对的数学公告 ID，元数据与 HTTP 回包均为离线构造。"""
import datetime as dt
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import announcements as ann
import arxiv_http
import crawler

DAY = dt.date(2026, 12, 22)
IDS = json.loads((Path(__file__).parent / 'fixtures/2026-12-22-math-ids.json').read_text())


def listing(ids, label="Tue, 22 Dec 2026"):
    heading = f'<h3>{label} (showing {len(ids)} of {len(ids)} entries )</h3>'
    return (heading + ''.join(f'<a href="/abs/{uid}">Abstract</a>' for uid in ids)).encode()


def feed(ids):
    # 故意设置成窗口外的投稿日，逆序返回，验证不依赖日期或 API 顺序。
    entries = ''.join(f'''<entry><id>http://arxiv.org/abs/{uid}v1</id>
        <title>Paper {uid}</title><author><name>A. Author</name></author>
        <published>2026-10-31T20:19:46Z</published><summary>Waves.</summary>
        <category term="math.NA"/></entry>''' for uid in reversed(ids))
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()


def test_math_announcement_replay_226_and_resume(tmp_path, monkeypatch):
    calls, batches = [], []

    def fetch(params, url=None, **kw):
        if url:
            category = url.split('/')[-2]
            calls.append(category)
            return SimpleNamespace(content=listing(IDS[category]))
        batch = params["id_list"].split(",")
        assert params["max_results"] == len(batch)
        batches.append(len(batch))
        return SimpleNamespace(content=feed(batch))

    monkeypatch.setattr(arxiv_http, "STATE", tmp_path)
    monkeypatch.setattr(arxiv_http, "request", fetch)
    papers = crawler.get_recent_papers(list(IDS), max_results=1, announcement_date=DAY)
    assert calls == ["math.NA", "math.AP"]
    assert batches == [100, 100, 26]
    assert papers.listing["counts"] == {"math.NA": 69, "math.AP": 158}
    assert len({p.get_short_id() for p in papers}) == len(papers) == 226
    assert papers.listing["sources"]["2612.33532"] == ["math.NA", "math.AP"]
    assert [ann.short_id(p.entry_id) for p in papers] == list(dict.fromkeys(IDS["math.NA"] + IDS["math.AP"]))
    previously_missing = {"2612.35506", "2612.35382", "2612.31418", "2612.31407", "2611.21854",
                          "2612.35437", "2612.35416", "2612.35414", "2612.35370", "2612.35495"}
    assert previously_missing <= set(papers.listing["ids"])
    again = ann.announced_papers(DAY, list(IDS), state=tmp_path, fetch=fetch)
    assert again.listing == papers.listing and len(calls) == 2 and len(batches) == 3
    na = ann.announced_papers(DAY, ["math.NA"], state=tmp_path, fetch=fetch)
    assert len(na) == 69 and batches[-1] == 69


def test_delayed_announcement_and_retry_only_bad_batch(tmp_path, monkeypatch):
    waits, batches = [], []
    monkeypatch.setattr(ann.time, "sleep", waits.append)

    def fetch(params, url=None):
        if url:
            if not waits:
                return SimpleNamespace(content=listing(["2612.30001"], "Mon, 21 Dec 2026"))
            return SimpleNamespace(content=listing(IDS["math.AP"]))
        batch = params["id_list"].split(",")
        batches.append(len(batch))
        if len(batches) == 2:
            batch[-1] = batch[0]  # 同样条数却不是同一集合
        return SimpleNamespace(content=feed(batch))

    papers = ann.announced_papers(DAY, ["math.AP"], state=tmp_path, fetch=fetch)
    assert len(papers) == 158
    assert waits == [60, 10]
    assert batches == [100, 58, 58]


def test_wrong_scope_weekend_old_identifier_and_incomplete_page(tmp_path):
    fetch = lambda *a, **kw: pytest.fail("禁止查询")
    assert ann.announced_papers(dt.date(2026, 12, 20), list(IDS), state=tmp_path, fetch=fetch) == []
    assert ann.announced_papers(dt.date(2026, 11, 12), list(IDS), state=tmp_path, fetch=fetch) == []
    with pytest.raises(ValueError):
        ann.announced_papers(DAY, ["cs.LG"], state=tmp_path, fetch=fetch)
    assert ann.short_id('http://arxiv.org/abs/math/0301234v2') == 'math/0301234'
    with pytest.raises(ValueError):
        ann.parse_listing('<h3>Tue, 22 Dec 2026 (showing first 2 of 4 entries)</h3>', DAY)


def test_429_respects_cooldown_then_retries(tmp_path, monkeypatch):
    now, seen = [1000.0], []
    monkeypatch.setattr(arxiv_http.time, "time", lambda: now[0])
    monkeypatch.setattr(arxiv_http.time, "sleep", lambda n: now.__setitem__(0, now[0] + n))

    def fetch(*args, **kwargs):
        seen.append(now[0])
        result = requests.Response()
        result.status_code = 429 if len(seen) == 1 else 200
        result.headers["Retry-After"] = "80"
        return result

    monkeypatch.setattr(arxiv_http.requests, "get", fetch)
    assert arxiv_http.request({}, state=tmp_path).status_code == 200
    arxiv_http.request(url="https://arxiv.org/pdf/1234.56789", state=tmp_path)
    assert seen == pytest.approx([1000, 1080, 1083.1])
    (tmp_path / 'api-retry-after').write_text('3000')
    with pytest.raises(arxiv_http.RateLimited):
        arxiv_http.request({}, state=tmp_path)
    assert len(seen) == 3

def test_complete_ids_but_invalid_metadata_is_retried_before_caching(tmp_path, monkeypatch):
    waits, batches = [], []
    monkeypatch.setattr(ann.time, "sleep", waits.append)

    def fetch(params, url=None):
        if url:
            return SimpleNamespace(content=listing(IDS["math.AP"]))
        batch = params["id_list"].split(",")
        batches.append(len(batch))
        content = feed(batch)
        if len(batches) == 2:
            content = content.replace(b"<summary>Waves.</summary>", b"", 1)
        if len(batches) == 3:
            content = content.replace(b"2026-10-31T20:19:46Z", b"invalid", 1)
        return SimpleNamespace(content=content)

    papers = ann.announced_papers(DAY, ["math.AP"], state=tmp_path, fetch=fetch)
    assert len(papers) == 158 and waits == [10, 20]
    assert batches == [100, 58, 58, 58]
    again = ann.announced_papers(DAY, ["math.AP"], state=tmp_path,
                                  fetch=lambda *a, **k: pytest.fail("只读已验证的批次"))
    assert all(p.summary == "Waves." for p in again)
