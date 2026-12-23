# 数学日报使用指南

## 第一次启用

项目按北京时间的公告日期，从 [math.NA 数值分析](https://arxiv.org/list/math.NA/recent) 和 [math.AP 偏微分方程分析](https://arxiv.org/list/math.AP/recent) 取回清单。论文交叉列入两类只处理一次。首次投稿时间单独记录，早期投稿、今天刚公告的论文也会进入今天的日报。未列入这两类的工作不会因作者命中而额外抓取。

1. 在项目根目录安装 `requirements.txt`。运行 `python src/main.py --check-list` 可查看两类数量、合并篇数及作者命中数。该命令会访问 arXiv 和缓存元数据，不调用模型，不下载 PDF，不发邮件。
2. 在 [tracked_authors.json](../tracked_authors.json) 查看或调整关注名单。作者分级、代表工作和别名见[名单与分级依据](TRACKED_AUTHORS.md)。如需仅按主题筛选，可将名单设为 `[]`。
3. 本地正式分析需要配置 `.env` 中选用的 AI 服务。首次建议用 `python src/main.py --no-email`。它会调用模型并产生费用，结果只写在本地。博客推送仅在工作流中执行。
4. 在 GitHub 上运行前，将本版本的源文件、作者名单和工作流放到默认分支。北京时间 10:40 启动主任务，另有四次[检查与补跑](#自动检查与补跑)。单轮总时限 60 分钟，分析步骤最多 48 分钟。手动核对不暂停定时任务。

## 添加关注作者

只编辑根目录的 `tracked_authors.json`，保留最外层的方括号。下面为示例，替换成 arXiv 元数据中的真实全名。没有关注作者时使用空数组。

```json
[
  {
    "name": "Alice Example",
    "aliases": ["Alice M. Example"],
    "enabled": true
  },
  {
    "name": "Ben Example",
    "force_priority_1": true
  }
]
```

| 字段 | 用途 |
|---|---|
| `name` | 必填，匹配论文作者列表中的任一位作者 |
| `aliases` | 可选，其他完整拼写组成的数组，默认空 |
| `enabled` | 可选，默认 `true`，设为 `false` 暂停关注 |
| `force_priority_1` | 可选，默认 `false`。设为布尔值 `true` 后必定进入一级，默认仍按论文内容判断 A/B/C 阅读深度 |
| `reading_level` | 可选。仅强制一级作者可以设置为 `"A"`，公告日报直接精读全文并跳过模型分级 |
| `notes` | 可选的说明。程序不把它放入模型提示、报告或进度记录 |

匹配前统一大小写、标点和空白。姓名顺序、重音和缩写差异请用 `aliases` 明确列出。仅姓名无法排除同名者，建议在设置强制一级前核对拼写。重复姓名、重复别名和错误的布尔值会报错。多位关注作者同时命中时，任意一位强制一级即对整篇生效。论文只分析一次。

**可见范围**　名单随仓库提交，有仓库读取权限的人能查看文件。博客和邮件会标出命中的关注作者与强制一级状态。公开仓库和公开博客请勿填写敏感备注。旧的 `authors.json`、服务器个人库和 Hermes 工具不会被普通日报当作你的名单。

## 研究分级

| 情况 | 处理 |
|---|---|
| 重点问题或方法是主要贡献，或命中特别关注作者 | 一级，下载 PDF、翻译摘要并生成四节导读 |
| 一般 PDE 的 PINN、神经算子、FNO、DeepONet、PINO 等求解方法及理论 | 二级，翻译标题和摘要 |
| 学习方法专门服务于 Maxwell、Helmholtz、均匀化、界面、多尺度基或 LOD 校正子等一级方向 | 一级。若一级方程只作为常规测试算例，通常归二级 |
| 命中普通关注作者 | 常规分级保留一级或二级，原本无关的论文提升至二级 |
| 无实质关联且未命中作者 | 保留基本信息和中文标题 |
| 分类无法解析、PDF 失败、导读或翻译缺失 | 等待补跑，不能降级或计作完成 |

作者规则由本地代码执行。语义相关性由模型根据标题、摘要与两级主题判断，可能出现误判。公告日报的一级论文按 A 全文、B 智能选页、C 前 10 页处理。A 和 B 按需读取图表和扫描页，报告标注实际读取范围。单篇和按首次投稿时间检索仍默认提取前 10 页文字。`-p 20` 或 `-p all` 对批量和单篇均生效，按手动指定范围提取文字。详见[分级阅读与离线核对](READING.md)。

## GitHub 设置清单

在仓库 **Settings → Secrets and variables → Actions** 中操作。先确认新版本已经在默认分支生效。旧版把两类共享的 150 条当作检索上限，过早扩大分类会挤占 NA 的名额。参见 [GitHub 变量说明](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables)。

| Repository variables | 本项目建议 |
|---|---|
| `ARXIV_CATEGORIES` | 改为 `math.NA,math.AP`，使用英文逗号。也允许只选其中一个 |
| `AI_PROVIDER`、`AI_MODEL` | 继续用 `deepseek`、`deepseek-v4-flash` |
| `ANALYSIS_MAX_TOKENS` | 可选，默认 `65536`。只控制 DeepSeek 非思考模式下最终导读的输出上限，日志中可核对 `max_tokens` |
| `PRIORITY_TOPICS`、`SECONDARY_TOPICS` | 沿用个人设置。留空时使用 [默认主题表](../.env.example)，自动过滤重复与空项 |
| `MAX_PAPERS`、`SEARCH_DAYS` | 可保留 `150`、`2`。公告按清单全取。前者仅限制旧检索，后者只扩展旧的自动投稿时间窗口 |
| `REPORT_TARGET_REPOSITORY` | `Caodk/PaperBlog`。留空不推送博客 |
| `REPORT_TARGET_PATH` | `content/arxivanalysis`，相对于目标仓库根目录 |

正式运行用到的 **Repository secrets** 包括 `DEEPSEEK_API_KEY` 和有目标仓库内容写入权限的 `REPORT_PUSH_TOKEN`，兼容已有的 `GH_PAGES_TOKEN`。如需邮件，再配置 `SMTP_SERVER`、`SMTP_PORT`、`SMTP_USERNAME`、`SMTP_PASSWORD`、`EMAIL_FROM`、`EMAIL_TO`。不启用邮件时可整组留空。请勿把密钥放入 Variables 或版本库。参见 [GitHub 密钥说明](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)。

在 **Actions → Daily Paper Analysis → Run workflow** 先保留默认的 `check_only`，查看合并数量和作者命中。取消勾选才会尝试正式处理。核对模式不会写正式进度、推送博客或发送邮件。参考 [GitHub 手动运行说明](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)。

## 自动检查与补跑

五个时段共用同一个 GitHub Actions 工作流，不需要额外服务器或新的密钥。下表以周五公告为例。时间均为北京时间，实际启动可能因 GitHub 排队而延迟。参见 [GitHub 定时调度说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)。

| 计划时间 | 目标公告日 | 工作 |
|---|---|---|
| 周五 10:40 | 周五 | 主任务，按官方清单抓取和分析 |
| 周五 12:00、18:00 | 周五 | 检查主任务和已保存的进度，补齐缺项 |
| 周六 00:00 | 周五 | 继续处理周五未完成的部分 |
| 周六 06:00 | 周五 | 最后检查，仍未完成时尝试发送一次告警 |

每次按**目标公告日**检查周末和 `arxiv_schedule.json` 中的停刊记录。周六凌晨仍会补周五。已完成的日报会核对存档、邮件回执和已配置的博客文件，确认未变后跳过安装分析依赖、抓取、模型调用、投递和重复上传。

### 指定日期补跑

- **补某一期**　进入 **Actions → Daily Paper Analysis → Run workflow**，选择已包含本版代码的分支，在 `report_date` 填公告日，例如 `2026-12-22`，取消勾选 `check_only` 后运行。留空则取本次手动运行首次创建时的北京时间日期。
- **重跑原任务**　进入原运行，选择 **Re-run jobs → Re-run all jobs**。本版按首次创建时间和原定时段确定公告日，原先指定过日期则沿用该日期。原任务仅核对时，重跑也仅核对。旧版本的运行会沿用原提交，补历史日期建议从新版本手动运行。参见 [GitHub 重跑说明](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)。
- **本地补跑**　`python src/main.py --announcement-date 2026-12-22 --no-email` 只在本地生成结果。`--date` 按投稿时间检索，用于历史对照。公告日超出 recent 页面覆盖范围时需要对应日期的公告缓存，程序不会用投稿时间推测。

### 如何判断上次出了什么问题

查看运行的 **Summary → 数学日报**。第一行的主任务记录与第二行的本期处理状态分开。主任务 `NOT_STARTED` 表示未查到同一分支当天 10:40 的正式调度记录，`INTERRUPTED` 表示该调度未成功结束，`FINISHED` 表示它执行成功。是否需要补跑还取决于公告、成品和回执。`RUNNING` 表示主任务尚未结束，本轮让它继续。若查询失败且进度仍可读取，状态为 `HISTORY_UNKNOWN`，暂缓分析和投递。

| 本期处理状态 | 判定和处理 |
|---|---|
| `NOT_SCHEDULED` | 周末或登记的停刊日，正常跳过 |
| `EMPTY_CONFIRMED` | 所选分类均有当天的完整官方清单，且每类明确列出 0 篇 |
| `WAITING_ANNOUNCEMENT` | 有分类的最新公告仍早于目标日，先在本次运行内等待两次，再留给下轮 |
| `RATE_LIMITED` | arXiv 返回 429，查看摘要中的最早重试时间。所有 arXiv 请求串行，间隔至少 3.1 秒，沿用服务端冷却时间 |
| `FETCH_FAILED` | 清单、ID、计数或元数据未通过检查。保留验证过的清单和每批最多 100 篇的元数据 |
| `ANALYSIS_PARTIAL`、`INTERRUPTED` | 分析、翻译、报告校验或运行中断，下次恢复逐篇进度 |
| `CONFIG_ERROR`、`SETUP_FAILED` | 核对服务商凭据、余额、依赖或初始化日志 |
| `REPORT_READY`、`DELIVERY_FAILED` | 分别查看博客和邮件状态，补未完成的环节。无法读取博客仓库时会先暂停本轮处理 |
| `NEEDS_REVIEW` | 同日文件的日期、ID 集合、完成标志或内容冲突，保留现有文件，人工核对 |
| `COMPLETE` | 成品已核验且已配置的交付渠道均已完成 |

例如两类合并有 101 篇，获取第 101 篇时限流，摘要会显示合计 101、已抓取 100。下次从剩余 1 篇继续。只读到其中一类且另一类公告还没出现时，合计显示“未知”。

### 交付和提醒

- **博客**　正式文件为 `results/arxiv_analysis_YYYY-MM-DD.md`。程序核对日期、完整标志、篇数、清单摘要和正文全部唯一 ID，排除检查点和 `.partial`。推送后从目标仓库默认分支回读并逐字节比较。若只缺博客，复用已核验的成品。检查的是仓库文件，网站构建与上线由目标仓库负责。
- **邮件**　邮件明确失败时可单独补发，博客可以先行发布。已发过的邮件跳过。发送中断、部分收件人被拒收、已有博客却丢失投递回执等情况会提示 `email_unknown`。请先检查收件箱和运行工件，系统不会盲目重发。
- **告警**　复用现有 SMTP 和 `EMAIL_TO`。模型密钥无效、余额或配额明确耗尽时提前提醒。其他故障等到次日 06:00 的检查仍未恢复才提醒。告警包含日期、阶段、计数、状态和 Actions 链接。同一公告日在回执有效时只发一次，明确拒收后可再试。未配置 SMTP 时查看 Actions 摘要和失败记录。
- **边界**　若 GitHub 没有启动任何一轮、读取原运行时间或下载进度工件失败，工作流自身无法可靠发送告警。可另外打开 [GitHub Actions 失败通知](https://docs.github.com/en/subscriptions-and-notifications/how-tos/managing-github-actions-notifications)。它可能对中间失败单独通知。

### 进度保留

`.tracker-state/days/YYYY-MM-DD/` 中的 `status.json` 记录当前阶段，`papers/` 保存已验证的逐篇结果，`delivery.json` 保存成品与邮件正文，`email.json` 和 `alert.json` 分别保存投递回执。清单、元数据、冷却记录和成功的分类、导读、翻译缓存一并保留。普通 `--clear-cache` 不清除逐篇进度。主题、作者规则、版本、页数或模型变化会影响未完成任务的逐篇复用，已核验的整期交付不会自动改写。

工作流只恢复同仓库、同分支、同一工作流、同一公告日的可信正式工件。进度工件 `tracker-progress-*` 和结果工件 `arxiv-analysis-results-*` 保留 30 天，可能包含未发布的导读与论文元数据。已完成后的检查沿用原工件。强制取消、上传失败或工件过期时，未保存进度可能需要重做，邮件去重也依赖保存的回执。参见 [GitHub 工件接口](https://docs.github.com/en/rest/actions/artifacts) 与 [gh run download](https://cli.github.com/manual/gh_run_download)。
