"""离线检查选页、公式和术语命中。复用日报代码，不请求模型、不写缓存。"""

import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from xml.etree import ElementTree

# 脚本也可以从仓库之外启动。只用安装包自带的模型信息，避免导入模块时联网。
if __name__ == "__main__":
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pdf_reader import essential_pages, inspect_pdf
from terminology import TERMS_PATH, matching_terms, paper_text
from translator import _protect_translation_math, _restore_translation_math, consistent_math


def audit_pdf(path):
    pages = inspect_pdf(path)
    if not pages:
        raise ValueError("PDF 没有页面")
    required = sorted(essential_pages(pages))
    # B 的最终页码通常还需语义判断。这里只给出不依赖模型的下界，避免把它误当成最终的选择。
    return {
        "file": path.name,
        "pages": len(pages),
        "B_required_pages": required,
        "B_needs_selection": len(required) < len(pages),
        "experiment_pages": [p.number for p in pages if p.experiment],
        "image_candidates": [p.number for p in pages if p.needs_image],
        "text_tables": sum(len(p.tables) for p in pages),
        "unreadable_or_blank": [p.number for p in pages if not p.text and not p.needs_image],
    }


def audit_atom(paths):
    seen = set()
    terms = json.loads(TERMS_PATH.read_text(encoding="utf-8-sig"))
    totals = dict(entries=0, duplicates=0, formula_papers=0, fragments=0, roundtrips=0, failures=0,
                  glossary_matches=0, glossary_size=sum(len(group) for group in terms.values()))
    for path in paths:
        for entry in ElementTree.parse(path).findall("{*}entry"):
            paper = SimpleNamespace(title=entry.findtext("{*}title", "").strip(),
                                    summary=entry.findtext("{*}summary", "").strip())
            key = (entry.findtext("{*}id"), paper.title, paper.summary)
            if key in seen:
                totals["duplicates"] += 1
                continue
            seen.add(key)
            totals["entries"] += 1
            totals["glossary_matches"] += len(matching_terms(paper_text(paper))[1])
            protected, parts = _protect_translation_math(paper)
            totals["fragments"] += len(parts)
            totals["formula_papers"] += int(bool(parts))
            # 用原文做往返，验证程序本身逐字符可逆。这里没有评估模型翻译质量。
            template = f"**中文标题**: {protected.title}\n\n**摘要翻译**: {protected.summary}"
            expected = f"**中文标题**: {paper.title}\n\n**摘要翻译**: {paper.summary}"
            try:
                restored = _restore_translation_math(template, parts, protected)
                passed = restored == expected and consistent_math(restored, paper)
            except ValueError:
                passed = False
            totals["roundtrips" if passed else "failures"] += 1
    if not totals["entries"]:
        raise ValueError("未找到 Atom 论文条目，请检查路径与日期")
    return totals


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", nargs="+", type=Path, help="一份或多份本地 PDF")
    parser.add_argument("--atom", type=Path, help="本地 Atom XML 文件或其所在目录")
    parser.add_argument("--date", help="只检查以 YYYY-MM-DD 开头的 Atom 批次文件")
    args = parser.parse_args(argv)
    if not (args.pdf or args.atom) or (args.date and not args.atom):
        parser.error("请提供 --pdf 或 --atom，--date 仅用于 --atom")
    result = {}
    try:
        if args.pdf:
            # 部分 PyMuPDF 版本首次读表会打印安装提示，避免混入机器可读的 JSON。
            with redirect_stdout(sys.stderr):
                result["pdf"] = [audit_pdf(path) for path in args.pdf]
        if args.atom:
            paths = args.atom.rglob("*.xml") if args.atom.is_dir() else [args.atom]
            result["atom"] = audit_atom(p for p in paths if not args.date or p.name.startswith(args.date))
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result.get("atom", {}).get("failures")))


if __name__ == "__main__":
    raise SystemExit(main())
