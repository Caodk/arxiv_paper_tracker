"""标题、摘要和 PDF 导读共用的本地术语表。只给模型与当前材料相关的条目。"""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

TERMS_PATH = Path(__file__).resolve().parents[1] / "terminology.json"

# 只出现缩写时也要提供对应的翻译语境，但不强制在标题中展开缩写。
_TOPICS = {
    "finite_element": r"\b(?:FEMs?|HDG|DG|Trefftz|Galerkin|finite elements?)\b",
    "multiscale": r"\b(?:S?LOD|(?:CEM )?G?MsFEM|multiscale|homogeni[sz]ation|correctors?)\b",
    "enrichment": r"\b(?:[GSX]+FEM|CutFEM|IFE|unfitted|interface|crack|enrich\w*|singularit\w*)\b",
    "maxwell": r"\b(?:Maxwell|Helmholtz|wavenumbers?|FEEC|de Rham|Nedelec|curl|electromagnet\w*)\b",
    "learning": r"\b(?:(?:FB|V)?PINNs?|FNO|PINO|DeepONet|SciML|neural|operator learning|deep Ritz)\b",
}


def _normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\s‐‑‒–—-]+", " ", text)


@lru_cache(maxsize=4)
def _dictionary(path, modified):
    # 每次启动使用本地表。按文件修改时间重新加载，缓存只由实际用到的译名决定。
    entries = json.loads(path.read_text(encoding="utf-8-sig"))
    terms = {}
    for group, pairs in entries.items():
        for source, target in pairs.items():
            if not source.strip() or not isinstance(target, str) or not target.strip():
                raise ValueError(f"术语表 {group} 含空词条")
            key = _normalize(source)
            if key in terms:
                raise ValueError(f"术语表词条重复 {source}")
            terms[key] = (group, source, target)
    # 英文复合词优先，避免将 scaled condition number 拆成 condition number。
    alternatives = []
    for i, key in enumerate(sorted(terms, key=len, reverse=True)):
        literal = re.escape(key)
        if key.endswith("ity"):
            literal = literal[:-1] + "(?:y|ies)"
        elif key.endswith(("ch", "sh", "x")):
            literal += "(?:es)?"
        elif not key.endswith("s"):
            literal += "s?"
        alternatives.append(f"(?P<t{i}>{literal})")
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)") if terms else None
    return pattern, [terms[k] for k in sorted(terms, key=len, reverse=True)]


def matching_terms(text):
    normalized = _normalize(text)
    pattern, items = _dictionary(TERMS_PATH, TERMS_PATH.stat().st_mtime_ns)
    groups = {group for group, expr in _TOPICS.items() if re.search(expr, normalized, re.I)}
    matched = {}
    if pattern:
        for match in pattern.finditer(normalized):
            group, source, target = items[match.lastindex - 1]
            matched[source] = target
            groups.add(group)
    return sorted(groups), matched


def glossary(text):
    groups, matched = matching_terms(text)
    if not matched:
        return groups, ""
    lines = "\n".join(f"{source} → {target}" for source, target in matched.items())
    return groups, (
        "【本文专业术语】\n按完整数学语境优先采用以下译法，同一概念在标题、摘要和导读中保持一致。"
        "保留人名、缩写和专有方法名，歧义以原文为准。例如渐近展开中表示一项的 corrector 可译为校正项。"
        "不要输出术语表或解释译名。\n" + lines
    )


def paper_text(paper, title_only=False):
    return paper.title if title_only else paper.title + "\n" + (getattr(paper, "summary", "") or "")


def local_glossary_id():
    # 本地 PDF 没有独立摘要，导读可匹配全文。首次提取前按术语表内容区分。
    from cache import fingerprint
    return fingerprint(TERMS_PATH.read_text(encoding="utf-8-sig"))
