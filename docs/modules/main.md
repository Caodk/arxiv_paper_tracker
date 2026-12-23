# main 模块

功能：程序入口，控制抓取/分析/邮件发送流程，并提供单论文分析模式。

主要函数：

- `main()` 解析参数，支持按公告日运行、只核对名单、历史检索、`--arxiv` 和 `--pdf`。`--single` 仅兼容旧命令。
- `fetch_paper_by_id(arxiv_id)`：通过 arXiv API 获取单篇元数据并返回 `SimplePaper`。
- `analyze_single_paper(arxiv_id, max_pages=10)`：单论文完整分析流程（下载、提取、分析、写文件）。

示例：

```bash
python src/main.py --check-list
python src/main.py --arxiv 2305.09582
```
