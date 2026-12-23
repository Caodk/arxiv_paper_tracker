# crawler 模块

普通日报通过 `get_recent_papers(..., announcement_date=day)` 进入 `announced_papers`。按分类核对公告标题、日期、预期条数及独立 ID，合并交叉列示。Atom API 每次请求最多 100 个 ID，核对集合后按公告次序返回 `AnnouncementPapers`。其 `listing` 保留独立的来源、ID、日期和分类统计。

```python
import datetime as dt
from crawler import get_recent_papers

papers = get_recent_papers(["math.NA", "math.AP"], announcement_date=dt.date(2026, 12, 22))
for p in papers:
    print(p.title, p.get_short_id())
```

历史 `--date` 按 `submittedDate` 检索并按首次投稿时间筛选，保留旧的 18:00 UTC 边界。它不用于核验公告。普通日报和历史检索都通过 `arxiv_http.request` 串行访问。公告尚未更新或校验失败时保留待办，不能推断当日为零篇。
