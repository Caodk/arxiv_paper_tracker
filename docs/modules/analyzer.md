# analyzer 模块

功能：从 PDF 提取文本并调用 AI 接口对论文进行深入分析或主题相关性判断。

主要函数：

- `extract_pdf_text(pdf_path, max_pages=10)`
  - 优先用 PyMuPDF，必要时回退至 pdfplumber。跳过无正文页。
  - 返回：字符串，包含每页文本和页码分隔标记。

- `check_topic_relevance(paper)`
  - 结合两级主题与 `tracked_authors.json` 的本地作者匹配结果分级。分类异常留待补跑。
  - 返回：`(priority:int, reason:str)`，其中 `priority` 为 0/1/2。

- `analyze_paper(pdf_path, paper)`
  - 作用：把 PDF 内容与论文元信息组成 prompt，通过 AI 生成详细分析（中文，Markdown，支持 MathJax）。
  - 返回 Markdown、用量和分析元数据的三元组。

示例用法：

```python
from analyzer import extract_pdf_text, analyze_paper

text = extract_pdf_text('papers/2305.09582.pdf', max_pages=10)
# analyze_paper 依赖于全局 ai_client，通常从 `main.py` 调用，传入 SimplePaper 对象。
```
