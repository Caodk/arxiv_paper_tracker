# 数学日报关注作者名单与分级依据

**2026 年 12 月 23 日定稿，共 19 人，17 人强制一级、2 人普通关注，另有 43 个别名。** 以下编号对应定稿时的名单顺序。日报只读取[正式名单](../tracked_authors.json)，后续调整见[数学日报使用指南](DAILY_MATH.md#添加关注作者)。

## 入选和分级

先看作者是否奠定了一个方法、建立了反复使用的理论工具，或在同一方向持续做出有影响的工作。再看这些工作在 Maxwell、FEEC、LOD、多尺度有限元和高阶 SGFEM 中解决了什么具体问题。只凭一篇相关合著论文，不进入关注名单。

**强制一级**适用于对当前方法或理论有基础性贡献，或持续推动核心实验方法的作者。**普通关注**也要求有系统成果，但只需精读其中特定方向的工作。两档都按作者本人判断，点名、合著重合度、样本发文量和预计调用量均不决定级别。

LOD 和多尺度方法的分级参考了 [Målqvist 与 Peterseim 的 LOD 专著](https://epubs.siam.org/doi/10.1137/1.9781611976458)和 [Chung、Efendiev 与 Hou 的多尺度降阶专著](https://link.springer.com/book/10.1007/978-3-031-20409-8)。下表列出各位作者的代表工作及其与当前课题的联系。

### 强制一级 · FEEC、混合元与 Maxwell

| 编号 | 作者 | 入选理由与代表工作 |
|---|---|---|
| 01 | **Daniele Boffi** | [谱逼近](https://www.cambridge.org/core/journals/acta-numerica/article/abs/finite-element-approximation-of-eigenvalue-problems/4BD87CC520C7E11CF402981AA58D77E2)和[三维 Maxwell 节点元](https://arxiv.org/abs/2204.10876)直接关系到离散紧性、伪模及网格条件。 |
| 02 | **Douglas N. Arnold** | [FEEC](https://arxiv.org/abs/0906.4325) 和[局部 L² 有界交换投影](https://arxiv.org/abs/2104.00184)给出从连续复形到离散稳定性的分析工具。 |
| 03 | **Ralf Hiptmair** | [计算电磁有限元](https://www.cambridge.org/core/journals/acta-numerica/article/finite-elements-in-computational-electromagnetism/C145D69E9F4109563E8EFFB9DB963C09)与 [p 版本离散紧性](https://arxiv.org/abs/0909.5079)支撑棱元梯度核和谱逼近分析。 |
| 04 | **Richard S. Falk** | 共同奠定 [FEEC](https://arxiv.org/abs/0906.4325)，参与构造[局部上链投影](https://arxiv.org/abs/1211.5893)和[保空间的泡变换](https://arxiv.org/abs/2312.13161)，可用于分析细尺度空间与局部富集。 |
| 05 | **Ragnar Winther** | 从 [FEEC](https://arxiv.org/abs/0906.4325) 和 [Falk–Winther 投影](https://arxiv.org/abs/1211.5893)到[高阶有限元的良态框架](https://arxiv.org/abs/1705.07113)，同时涉及核空间与基函数条件数。 |
| 06 | **Jens Markus Melenk** | 在[透明边界](https://arxiv.org/abs/1803.01619)和[阻抗边界](https://arxiv.org/abs/2201.02602)下分别分析 Maxwell 的波数显式 hp 误差，可据此核对稳定性及正则性假设。 |

### 强制一级 · LOD 与多尺度波动

| 编号 | 作者 | 入选理由与代表工作 |
|---|---|---|
| 07 | **Daniel Peterseim** | [LOD 奠基论文](https://arxiv.org/abs/1110.0692)与[超局部化](https://arxiv.org/abs/2107.13211)直接决定如何分析校正子的衰减和截断误差。 |
| 08 | **Axel Målqvist** | 从[多尺度基的局部化](https://arxiv.org/abs/1110.0692)到[高对比度扩散](https://arxiv.org/abs/1610.07398)，给出判断局部化常数是否依赖对比度的依据。 |
| 09 | **Patrick Henning** | 推动 [LOD 边界处理](https://arxiv.org/abs/1308.3379)和 [H(curl) 数值均匀化](https://arxiv.org/abs/1706.02966)，与你的边界约束和核分解直接相关。 |
| 10 | **Barbara Verfürth** | 从 [H(curl) 均匀化](https://arxiv.org/abs/1706.02966)到独立研究[不定时谐 Maxwell](https://arxiv.org/abs/1710.03123)，直接对应高频局部化的稳定性。 |

### 强制一级 · 多尺度有限元与局部谱空间

| 编号 | 作者 | 入选理由与代表工作 |
|---|---|---|
| 11 | **Thomas Y. Hou** | [经典 MsFEM](https://doi.org/10.1006/jcph.1997.5682)和[高频 Helmholtz 多尺度逼近](https://arxiv.org/abs/2105.04080)为比较粗空间与局部基提供两种构造。 |
| 12 | **Yalchin Efendiev** | 共同提出 [GMsFEM](https://arxiv.org/abs/1301.2866) 与 [CEM-GMsFEM](https://arxiv.org/abs/1704.03193)，是比较局部谱选取和约束能量最小化的关键来源。 |
| 13 | **Eric T. Chung** | 参与提出 [CEM-GMsFEM](https://arxiv.org/abs/1704.03193)，并将多尺度方法用于[高对比度波动](https://arxiv.org/abs/2407.04364)和 [Maxwell 问题](https://arxiv.org/abs/2604.26449)。 |
| 14 | **Chupeng Ma**（马楚鹏） | 建立[多尺度谱 GFEM 统一框架](https://arxiv.org/abs/2311.08761)，并研究[局部调和逼近与超局部化](https://arxiv.org/abs/2610.25230)，直接连接局部谱空间与 SLOD。 |

### 强制一级 · SGFEM 与高阶界面富集

| 编号 | 作者 | 入选理由与代表工作 |
|---|---|---|
| 15 | **Uday Banerjee** | 共同提出 [SGFEM](https://arxiv.org/abs/1104.0960)，并分析[界面问题的稳定性与迭代求解](https://arxiv.org/abs/1603.08571)，可用于区分富集空间和线性求解的影响。 |
| 16 | **Qinghui Zhang**（张庆辉） | [二阶界面 SGFEM](https://doi.org/10.1016/j.cma.2020.112889) 是高阶构造的直接前身，[凝聚型 GFEM](https://arxiv.org/abs/2002.00425)提供另一种控制自由度的做法。 |
| 17 | **Quanling Deng**（邓权灵） | 从[一维高阶 SGFEM](https://arxiv.org/abs/1810.10299)、[间断解富集](https://arxiv.org/abs/2204.07665)到[二维 HoSGFEM](https://arxiv.org/abs/2510.22796)，形成连续的高阶界面研究，直接对应你的复现实验。 |

### 普通关注 · 自适应方法与波动离散

| 编号 | 作者 | 入选理由与代表工作 |
|---|---|---|
| 18 | **Yuwen Li**（李雨文） | 已有[自适应 FEEC](https://arxiv.org/abs/1811.11143)与 [Helmholtz 自适应 LOD](https://arxiv.org/abs/2609.24776)两条线。重点跟进自适应、富集和核相容估计，其他离散问题先读摘要。 |
| 19 | **Huangxin Chen**（陈黄鑫） | 长期研究[高波数 HDG](https://arxiv.org/abs/1207.3419)与 [Maxwell 离散](https://arxiv.org/abs/1503.07696)，近期延伸至 [Maxwell LOD](https://arxiv.org/abs/2612.20519)。重点跟进波动与局部化，其他应用先读摘要。 |

## 同一篇论文命中多人时

日报先按 arXiv ID 合并同日 `math.NA`、`math.AP` 两类公告。每篇文章只处理一次，保留全部不同的命中作者。主名和别名共用同一人的设置，出现几种写法都只显示一次主名。

| 命中情况 | 原判无关 | 原判二级 | 原判一级 |
|---|---|---|---|
| 无关注作者 | 无关 | 二级 | 一级 |
| 一位或多位普通关注作者 | 二级 | 二级 | 一级 |
| 任意一位强制一级作者 | 一级 | 一级 | 一级 |

强制一级由本地规则确定，即使文章换了方向也一样。公告日报默认仍按论文内容判断 A/B/C 阅读深度，只有额外指定 `"reading_level": "A"` 的强制一级作者才直接进入全文精读并跳过模型分级。普通关注在主题分类成功后保底，分类失败仍需补跑。规则只作用于本期获取的数学论文，不逐人扩展检索，也不承诺跨日期永久去重。

- [FEEC 与 Hodge 理论](https://arxiv.org/abs/0906.4325) 同时命中 Arnold、Falk、Winther。三人均能单独触发一级，合著时只生成一篇导读。
- [LOD 奠基论文](https://arxiv.org/abs/1110.0692) 的 `Axel Malqvist` 归到 `Axel Målqvist`，与 Daniel Peterseim 一起标为强制一级。
- [大波数时谐 Maxwell LOD](https://arxiv.org/abs/2612.20519) 在本版名单中仅命中陈黄鑫。主题判一级就保留一级，单靠作者保底二级。
- [轴对称 Euler 问题](https://arxiv.org/abs/2612.31997) 署名 `Thomas Yizhao Hou`。尽管主题偏离多尺度有限元，仍会由 Thomas Y. Hou 的一级规则触发导读。

[公告合并](../src/announcements.py#L126) · [姓名匹配](../src/author_store.py#L57) · [作者优先级](../src/analyzer.py#L856) · [阅读分级](../src/analyzer.py#L901) · [按篇提交](../src/main.py#L449)

## 姓名与别名核对

19 个主名和 43 个显式别名共 62 种写法。程序统一大小写、标点和空白，按规范化后的完整姓名匹配。例如 `Eric T.Chung` 已等价于 `Eric T. Chung`。不重复写入这些等价项，跨作者或同一作者出现规范化重名都会被校验拒绝。

下表将论文元数据中已核对的 8 个别名与另外 35 个兼容写法分列。后者包括中文、姓在前、缩写或无重音拼写，未必在 arXiv 出现过。姓名匹配无法依据单位或 ORCID 区分同名者，首字母缩写仍可能误认。单独的姓氏、未经证实的拼写变体和 `Y. Li`、`H. Chen`、`C. Ma`、`Q. Zhang`、`Q. Deng` 等过短写法均未加入。

| 编号 | 主名 | 论文元数据中的别名 | 其他兼容写法 |
|---|---|---|---|
| 01 | Daniele Boffi | — | D. Boffi |
| 02 | Douglas N. Arnold | — | [Douglas Arnold](https://arxiv.org/pdf/1210.6256)、D. N. Arnold |
| 03 | Ralf Hiptmair | [R. Hiptmair](https://doi.org/10.1017/S0962492902000041) | — |
| 04 | Richard S. Falk | — | R. S. Falk、Richard Falk |
| 05 | Ragnar Winther | — | R. Winther |
| 06 | Jens Markus Melenk | [Jens M. Melenk](https://arxiv.org/abs/2201.02602) | [J. M. Melenk](https://doi.org/10.1016/S0045-7825%2896%2901087-0) |
| 07 | Daniel Peterseim | — | D. Peterseim |
| 08 | Axel Målqvist | [Axel Malqvist](https://arxiv.org/abs/1110.0692) | A. Målqvist、A. Malqvist |
| 09 | Patrick Henning | — | P. Henning |
| 10 | Barbara Verfürth | — | Barbara Verfuerth、Barbara Verfurth、B. Verfürth、B. Verfuerth、B. Verfurth |
| 11 | Thomas Y. Hou | [Thomas Yizhao Hou](https://arxiv.org/abs/2612.31997) | T. Y. Hou、Thomas Hou |
| 12 | Yalchin Efendiev | [Y. Efendiev](https://arxiv.org/abs/1302.7071) | — |
| 13 | Eric T. Chung | [Eric Chung](https://arxiv.org/abs/1705.05959)、[Eric Tsz Shun Chung](https://arxiv.org/abs/2606.04864) | [Tsz Shun Eric Chung](https://www.math.cuhk.edu.hk/~tschung/web-cv.pdf)、E. T. Chung |
| 14 | Chupeng Ma | — | [马楚鹏](https://tianyuan.xmu.edu.cn/cn/info/1691/25515.htm)、Ma Chupeng、MaChupeng |
| 15 | Uday Banerjee | [U. Banerjee](https://arxiv.org/abs/1104.0960) | — |
| 16 | Qinghui Zhang | — | [张庆辉](https://homepage.hit.edu.cn/zhangqinghui)、Zhang Qinghui、ZhangQinghui |
| 17 | Quanling Deng | — | [邓权灵](https://ymsc.tsinghua.edu.cn/info/1033/4498.htm)、Deng Quanling、DengQuanling |
| 18 | Yuwen Li | — | [李雨文](https://person.zju.edu.cn/ywl)、Li Yuwen、LiYuwen |
| 19 | Huangxin Chen | — | [陈黄鑫](https://math.xmu.edu.cn/info/1084/6993.htm)、Chen Huangxin、ChenHuangxin |

### 单位仅供身份复核

| 作者 | 身份来源 |
|---|---|
| 马楚鹏 · Chupeng Ma | [大湾区大学](https://tianyuan.xmu.edu.cn/cn/info/1691/25515.htm) · [同场英文报告](https://tianyuan.xmu.edu.cn/info/1691/31201.htm) |
| 张庆辉 · Qinghui Zhang | [哈尔滨工业大学（深圳）](https://homepage.hit.edu.cn/zhangqinghui) · [SGFEM 学术报告](https://maths.scnu.edu.cn/a/20230814/7632.html) |
| 邓权灵 · Quanling Deng | [清华大学丘成桐数学科学中心](https://ymsc.tsinghua.edu.cn/info/1033/4498.htm) · [个人主页](https://quanlingdeng.github.io/) |
| 李雨文 · Yuwen Li | [浙江大学](https://person.zju.edu.cn/ywl) · [个人主页](https://sites.google.com/view/liyuwen/) |
| 陈黄鑫 · Huangxin Chen | [厦门大学](https://math.xmu.edu.cn/info/1084/6993.htm) |

张庆辉的哈工大主页列出深圳理学院，报告简介记载其博士毕业于中山大学。单位变动不会改变姓名匹配。

## 核验记录

用同一批 2026 年 1 月至 12 月的 [math.NA](https://arxiv.org/list/math.NA/2026-12?show=2000) 与 [math.AP](https://arxiv.org/list/math.AP/2026-12?show=2000) 月表检查别名。12 月仅到核查时已公布的条目。两类分别有 6,960 和 10,506 条，跨列重复 430 个 ID，合计 17,036 篇。

| 配置 | 命中论文 | 命中强制一级作者的论文 | 命中多名关注作者的论文 |
|---|---:|---:|---:|
| 只用主名 | 83 | 56 | 3 |
| 加上别名 | 91 | 64 | 3 |

别名多识别 8 篇，其中 [Eric Chung](https://arxiv.org/abs/2606.06839) 和 [Eric Tsz Shun Chung](https://arxiv.org/abs/2606.04864) 合计补回 7 篇，[Thomas Yizhao Hou](https://arxiv.org/abs/2612.31997) 补回 1 篇。64 篇是命中强制一级作者的总数，其中部分论文原本就可能由主题判为一级。这里只核对名字和规则，未逐篇鉴别同名者，也未运行 AI 分类或 PDF 导读。

另选 124 篇已知数学论文的 Atom 署名，覆盖全部 19 人。逐篇模拟三种分类缓存结果，372 个分级用例全部通过。17 位强制一级作者各自单独命中也能生效。12 月 22 日的本地公告缓存合并后有 226 篇，命中李雨文和 Thomas Y. Hou 各 1 篇。
