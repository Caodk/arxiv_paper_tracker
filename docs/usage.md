# 使用示例

## 手动分析单篇论文

```bash
python src/main.py --arxiv 2305.09582
```

可选：设置页数

```bash
python src/main.py --arxiv 2305.09582 -p 20
```

## 本地定时或手动运行全部流程

日常运行按北京时间读取数学公告。具体配置和补跑方式见[数学日报使用指南](DAILY_MATH.md)。

```bash
python src/main.py --check-list
python src/main.py
python src/main.py --announcement-date 2026-12-22 --no-email
```

正式运行在 `results/` 中生成按公告日命名的 Markdown，按需配置 SMTP。仅核对名单时不会分析、发信或发布。GitHub 的自动检查只在 Actions 中执行。本地补跑请用 `--announcement-date`，网页补跑请填写 `report_date` 并关闭 `check_only`。详见[失败状态和补跑方法](DAILY_MATH.md#自动检查与补跑)。
