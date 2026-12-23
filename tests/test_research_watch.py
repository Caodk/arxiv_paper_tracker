"""本地作者匹配与主题分级。测试姓名均为构造数据，不读取个人名单。"""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import analyzer
import author_store
import cache
import config
import translator
from models import SimplePaper


def paper(*names, category="math.NA"):
    return SimplePaper(SimpleNamespace(
        title="A neural PDE solver", summary="Learning a local multiscale corrector.",
        authors=[SimpleNamespace(name=n) for n in names], published="2026-10-31T19:00:00Z",
        tags=[SimpleNamespace(term=category)], id="https://arxiv.org/abs/2612.31407v1",
    ))


@pytest.fixture
def watch(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    path = tmp_path / "tracked_authors.json"
    path.write_text(json.dumps([
        {"name": "A. First", "aliases": ["Alice First"], "notes": "private note"},
        {"name": "B. Second", "enabled": False, "force_priority_1": True},
        {"name": "C. Third", "force_priority_1": True, "aliases": ["Claire Third"]},
    ]), encoding="utf-8")
    monkeypatch.setattr(author_store, "TRACKED_PATH", path)
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: pytest.fail("不应访问模型"))
    return path


@pytest.mark.parametrize("initial,expected", [(0, 2), (2, 2), (1, 1)])
def test_regular_author_priority_floor_and_cache(watch, initial, expected):
    p = paper("  ALICE   First ", "B. Second")
    author_store.match_authors([p])
    assert p.tracked_authors == ("A. First",) and not p.forced_authors
    depth = ("B", "主方法") if initial == 1 else ()
    cache.cache_classification(analyzer.classification_key(p), initial, "主题", *depth)
    assert analyzer.check_topic_relevance(p)[0] == expected
    # 已有缓存时删除名单仍应立即取消保底。
    watch.write_text("[]", encoding="utf-8")
    author_store.match_authors([p])
    assert analyzer.check_topic_relevance(p)[0] == initial


def test_forced_author_aliases_exact_names_and_math_scope(watch):
    selected = paper("A First", "A. First", "Claire Third", category="math.AP")
    disabled = paper("B. Second")
    unrelated = paper("Claire Third", category="cs.LG")
    partial = paper("First", "A. First Jr.")
    cross = paper("C Third", category="cs.LG")
    cross.announcement_categories = ["math.NA"]
    author_store.match_authors([selected, disabled, unrelated, partial, cross])
    assert selected.tracked_authors == ("A. First", "C. Third")
    assert selected.forced_authors == ("C. Third",)
    for p in (selected, cross):
        cache.cache_classification(analyzer.classification_key(p), 1, "主题", "B", "方法")
    assert analyzer.check_topic_relevance(selected)[0] == analyzer.check_topic_relevance(cross)[0] == 1
    assert not any(p.tracked_authors for p in (disabled, unrelated, partial))
    assert author_store.author_label(selected) == "A. First、C. Third（强制一级）"
    assert "private note" not in str(analyzer._build_classification_messages(selected, selected.summary))


@pytest.mark.parametrize("authors", [
    [{"name": "A", "force_priority_1": "false"}],
    [{"name": "A"}, {"name": "B", "aliases": ["a"]}],
    [{"name": "X", "aliases": [" "]}],
])
def test_invalid_watchlist_fails_closed(authors):
    with pytest.raises(ValueError):
        author_store.validate(authors)


def test_ai_classification_failure_is_not_a_topic_decision(watch, monkeypatch):
    p = paper("Alice First")
    author_store.match_authors([p])
    client = Mock()
    client.structured_chat_completion_with_usage.side_effect = ValueError("schema")
    client.chat_completion.return_value = "incomplete"
    monkeypatch.setattr(analyzer, "get_ai_client", lambda: client)
    with pytest.raises(RuntimeError, match="分类失败"):
        analyzer.check_topic_relevance(p)
    assert cache.get_cached_classification(analyzer.classification_key(p)) is None
    client.chat_completion.return_value = "不相关"
    assert analyzer.check_topic_relevance(p)[0] == 2
    assert cache.get_cached_classification(analyzer.classification_key(p))[0] == 0


def test_topics_and_cache_keys_follow_configuration(watch, monkeypatch):
    p = paper("Tester")
    first = analyzer.classification_key(p)
    monkeypatch.setattr(analyzer, "SECONDARY_TOPICS", ["PINN", "算子学习"])
    for prompt in (analyzer._build_classification_messages(p, p.summary)[1]["content"],
                   analyzer._build_classification_fallback_prompt(p, p.summary)):
        assert analyzer.CLASSIFICATION_RULES in prompt
        assert "FNO" in prompt and "DeepONet" in prompt and "常规测试算例" in prompt
    assert analyzer.classification_key(p) != first
    monkeypatch.setenv("SECONDARY_TOPICS", " PINN| |算子学习|PINN||")
    assert config._topics("SECONDARY_TOPICS", []) == ["PINN", "算子学习"]
    assert len(config.default_priority_topics) == 15 and len(config.default_secondary_topics) == 13
    first = analyzer.classification_key(p)
    p.entry_id = p.entry_id.replace("v1", "v2")
    assert analyzer.classification_key(p) != first
    cache.cache_translation("key", "title", title_only=True)
    assert cache.get_cached_translation("key", title_only=True) == "title"
    assert cache.get_cached_translation("key") is None
    monkeypatch.setattr(config, "AI_MODEL", "another-model")
    assert cache.get_cached_translation("key", title_only=True) is None


@pytest.mark.parametrize("bad", ["", "**翻译出错**: timeout", "**中文标题**: 单独标题", "invalid"])
def test_invalid_translations(bad):
    assert not translator.valid_translation(bad)
