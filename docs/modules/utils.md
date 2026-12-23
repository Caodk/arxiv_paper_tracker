# utils 模块

功能：包含文件写入、下载与清理等辅助函数，用于结果生成与文件管理。

主要函数：

- `write_to_conclusion(priority_analyses, secondary_analyses, irrelevant_papers=None, filename=None)`
  - 写入指定的 Markdown 文件。日报在独立校验通过后按公告日定名。

- `write_single_analysis(paper, analysis, filename: str = None)`
  - 作用：为单论文分析生成更简洁的 Markdown 文件。

- `download_paper(paper, output_dir)`
  - 下载至独立的临时 PDF，检查文件头和可读性。

- `delete_pdf(pdf_path)`
  - 仅允许删除本进程下载的文件，保护用户同名文件。

示例：

```python
from utils import write_to_conclusion
file = write_to_conclusion(priority_analyses, secondary_analyses)
```
