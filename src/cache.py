# cache.py - 缓存模块
# 用于保存中间结果，避免重复调用大模型

import json
import hashlib
import logging
import tempfile
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional, Any

logger = logging.getLogger(__name__)

# 缓存目录
# 仅正式 Actions 把各阶段缓存放入本期进度，避免补跑时重复请求已成功的模型调用。
CACHE_DIR = (Path(".tracker-state/ai-cache") if os.getenv("TRACKER_PROGRESS_CACHE") == "true"
             else Path(__file__).parent.parent / ".cache")

# 缓存过期时间（小时）
CACHE_EXPIRY_HOURS = {
    "papers": 24,           # 论文列表缓存24小时
    "classification": 72,   # 分类结果缓存72小时
    "analysis": 168,        # 分析结果缓存7天
    "translation": 168,     # 翻译结果缓存7天
}


def fingerprint(*parts) -> str:
    """顺序稳定且不在缓存文件名中明文写入论文和配置内容。"""
    encoded = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def atomic_json(path: Path, data) -> None:
    """中断或并发时只能读到写完的 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as fp:
        tmp = Path(fp.name)
        try:
            json.dump(data, fp, ensure_ascii=False)
        except Exception:
            fp.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _ensure_cache_dir():
    """确保缓存目录存在"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # 创建 .gitignore 防止缓存被提交
    gitignore = CACHE_DIR / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("*\n!.gitignore\n")


def _get_cache_path(cache_type: str, key: str) -> Path:
    """获取缓存文件路径"""
    _ensure_cache_dir()
    # 使用 MD5 哈希处理 key，避免文件名过长或含特殊字符
    safe_key = hashlib.md5(key.encode()).hexdigest()
    return CACHE_DIR / f"{cache_type}_{safe_key}.json"


def _is_cache_valid(cache_data: dict, cache_type: str) -> bool:
    """检查缓存是否有效（未过期）"""
    if "timestamp" not in cache_data:
        return False
    
    cached_time = datetime.fromisoformat(cache_data["timestamp"])
    # 兼容旧缓存 (无时区信息) — 视为 UTC, 旧缓存会因此多几分钟到几小时有效期
    if cached_time.tzinfo is None:
        cached_time = cached_time.replace(tzinfo=timezone.utc)
    expiry_hours = CACHE_EXPIRY_HOURS.get(cache_type, 24)
    return datetime.now(timezone.utc) - cached_time < timedelta(hours=expiry_hours)


def get_cache(cache_type: str, key: str) -> Optional[Any]:
    """
    获取缓存数据
    
    Args:
        cache_type: 缓存类型 (papers, classification, analysis, translation)
        key: 缓存键（如 arxiv_id 或日期字符串）
    
    Returns:
        缓存的数据，如果不存在或已过期则返回 None
    """
    cache_path = _get_cache_path(cache_type, key)
    
    if not cache_path.exists():
        return None
    
    try:
        with open(cache_path, 'r', encoding='utf-8') as f:
            cache_data = json.load(f)
        
        if (cache_data.get("key") == key and cache_data.get("cache_type") == cache_type
                and _is_cache_valid(cache_data, cache_type)):
            logger.debug(f"缓存命中: {cache_type}/{key}")
            return cache_data.get("data")
        else:
            logger.debug(f"缓存过期: {cache_type}/{key}")
            return None
            
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning(f"缓存读取失败: {cache_path}, 错误: {e}")
        return None


def set_cache(cache_type: str, key: str, data: Any) -> bool:
    """
    设置缓存数据
    
    Args:
        cache_type: 缓存类型
        key: 缓存键
        data: 要缓存的数据
    
    Returns:
        是否成功
    """
    cache_path = _get_cache_path(cache_type, key)
    
    try:
        cache_data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cache_type": cache_type,
            "key": key,
            "data": data
        }
        
        atomic_json(cache_path, cache_data)
        
        logger.debug(f"缓存写入: {cache_type}/{key}")
        return True
        
    except Exception as e:
        logger.warning(f"缓存写入失败: {cache_path}, 错误: {e}")
        return False


def clear_cache(cache_type: Optional[str] = None) -> int:
    """
    清除缓存
    
    Args:
        cache_type: 要清除的缓存类型，None 表示清除所有
    
    Returns:
        清除的文件数量
    """
    if not CACHE_DIR.exists():
        return 0
    
    count = 0
    pattern = f"{cache_type}_*.json" if cache_type else "*.json"
    
    for cache_file in CACHE_DIR.glob(pattern):
        try:
            cache_file.unlink()
            count += 1
        except Exception as e:
            logger.warning(f"删除缓存失败: {cache_file}, 错误: {e}")
    
    logger.info(f"清除了 {count} 个缓存文件")
    return count


def get_cache_stats() -> dict:
    """获取缓存统计信息"""
    if not CACHE_DIR.exists():
        return {"total": 0, "by_type": {}, "size_mb": 0}
    
    stats = {"total": 0, "by_type": {}, "size_mb": 0}
    total_size = 0
    
    for cache_file in CACHE_DIR.glob("*.json"):
        stats["total"] += 1
        total_size += cache_file.stat().st_size
        
        # 按类型统计
        cache_type = cache_file.stem.rsplit('_', 1)[0]
        stats["by_type"][cache_type] = stats["by_type"].get(cache_type, 0) + 1
    
    stats["size_mb"] = round(total_size / 1024 / 1024, 2)
    return stats


# ============ 便捷函数 ============

def cache_papers_list(date_key: str, papers_data: list) -> bool:
    """缓存论文列表"""
    return set_cache("papers", date_key, papers_data)


def get_cached_papers_list(date_key: str) -> Optional[list]:
    """获取缓存的论文列表"""
    return get_cache("papers", date_key)


def cache_classification(arxiv_id: str, priority: int, reason: str, reading_level=None, reading_reason=None) -> bool:
    """缓存论文分类结果"""
    return set_cache("classification", arxiv_id, {
        "priority": priority, "reason": reason, "reading_level": reading_level, "reading_reason": reading_reason,
    })


def get_cached_classification(arxiv_id: str) -> Optional[tuple]:
    """获取缓存的分类结果，返回 (priority, reason) 或 None"""
    data = get_cache("classification", arxiv_id)
    if (isinstance(data, dict) and type(data.get("priority")) is int and data["priority"] in (0, 1, 2)
            and isinstance(data.get("reason"), str) and data["reason"].strip()):
        level, why = data.get("reading_level"), data.get("reading_reason")
        if data["priority"] == 1:
            if level in ("A", "B", "C") and isinstance(why, str) and why.strip():
                return 1, data["reason"], level, why
        elif level is None and why is None:
            return data["priority"], data["reason"]
    return None


def public_analysis_meta(metadata: dict) -> dict:
    """保留模型与页码等可追溯信息，排除可能含请求内容的原始异常。"""
    return {k: v for k, v in metadata.items() if "error" not in k and not k.endswith("_reason")}


def cache_analysis(arxiv_id: str, analysis: str, metadata: Optional[dict] = None) -> bool:
    """缓存论文分析结果"""
    payload = {"analysis": analysis}
    if metadata:
        payload["metadata"] = public_analysis_meta(metadata)
    return set_cache("analysis", arxiv_id, payload)


def get_cached_analysis(arxiv_id: str) -> Optional[tuple]:
    """获取缓存的分析结果，返回 (analysis, metadata) 或 None"""
    data = get_cache("analysis", arxiv_id)
    if data is None:
        return None
    if isinstance(data, dict) and "analysis" in data:
        return data["analysis"], data.get("metadata") or {}
    if isinstance(data, str):
        return data, {}
    return None


def build_analysis_cache_key(base_key: str, request_state: Optional[dict] = None) -> str:
    state = request_state or {}
    provider = state.get("provider") or "unknown"
    model = state.get("effective_model") or "unknown"
    thinking_applied = "on" if state.get("thinking_applied") else "off"
    budget = state.get("thinking_budget")
    effort = state.get("thinking_effort") or ""
    schema_version = state.get("analysis_schema_version") or "paper_analysis_v2_cleanup"
    structured_mode = state.get("structured_output_mode") or state.get("structured_mode") or "structured"
    budget_part = "" if budget is None else str(budget)
    # 请求阶段 cleanup_applied 默认为 False，实际响应才可以用它判定是否真正整理成功。
    cleanup_enabled = (state.get("cleanup_applied") if state.get("cleanup_attempted")
                       else state.get("cleanup_requested") or state.get("cleanup_applied"))
    cleanup_state = "on" if cleanup_enabled else "off"
    cleanup_provider = state.get("cleanup_provider") if cleanup_enabled else ""
    cleanup_model = state.get("cleanup_effective_model") if cleanup_enabled else ""
    cleanup_thinking = "on" if cleanup_enabled and state.get("cleanup_thinking_applied") else "off"
    cleanup_budget = state.get("cleanup_budget") if cleanup_enabled else None
    cleanup_effort = state.get("cleanup_effort") if cleanup_enabled else ""
    cleanup_budget_part = "" if cleanup_budget is None else str(cleanup_budget)
    coverage = fingerprint(*(state.get(key) for key in (
        "reading_level", "reading_protocol", "page_plan", "visual_mode", "glossary_id",
    )))
    return (
        f"{base_key}|{provider}|{model}|thinking={thinking_applied}|budget={budget_part}|"
        f"coverage={coverage}|pages={state.get('max_pages', 10)}|input={state.get('input_fingerprint', '')}|"
        f"effort={effort}|schema={schema_version}|structured={structured_mode}|"
        f"cleanup_requested={bool(state.get('cleanup_requested'))}|cleanup={cleanup_state}|cleanup_provider={cleanup_provider or 'none'}|"
        f"cleanup_model={cleanup_model or 'none'}|cleanup_thinking={cleanup_thinking}|"
        f"cleanup_budget={cleanup_budget_part}|cleanup_effort={cleanup_effort}"
    )


def _translation_key(arxiv_id: str, title_only: bool) -> str:
    from config import AI_PROVIDER, AI_MODEL
    return fingerprint("fem-translation-v1", arxiv_id, AI_PROVIDER, AI_MODEL, "title" if title_only else "abstract")


def cache_translation(arxiv_id: str, translation: str, title_only: bool = False) -> bool:
    """缓存翻译结果"""
    cache_key = _translation_key(arxiv_id, title_only)
    return set_cache("translation", cache_key, translation)


def get_cached_translation(arxiv_id: str, title_only: bool = False) -> Optional[str]:
    """获取缓存的翻译结果"""
    cache_key = _translation_key(arxiv_id, title_only)
    return get_cache("translation", cache_key)
