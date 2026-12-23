# translator.py - 翻译摘要模块

import logging
import re
from collections import Counter
from types import SimpleNamespace

from pydantic import BaseModel, ConfigDict, Field, field_validator

from config import AIConfigurationError, AITransientError, AI_MODEL, AI_PROVIDER, add_metrics, get_ai_client
from cache import get_cached_translation, cache_translation, fingerprint
from terminology import glossary, paper_text

logger = logging.getLogger(__name__)

# 旧缓存可能含已损坏的公式；修复后不能继续把这些译文当作有效结果复用。
TRANSLATION_SCHEMA_VERSION = "translation_v3_fem_fields"
_MATH_FRAGMENT_RE = re.compile(
    r"(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$"
    r"|(?<![\\$])\$(?!\$)[\s\S]*?(?<!\\)\$(?!\$)"
    r"|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]"
    r"|\\begin\{(?P<env>(?:equation|align|aligned|alignat|gather|gathered|multline|eqnarray|flalign|cases|split|displaymath|math)\*?)\}"
    r"[\s\S]*?\\end\{(?P=env)\}"
    r"|\\(?:cite[pt]?|eqref|ref)\{[^{}]*\}"
)


def _protect_translation_math(paper, translate_title_only=False):
    # 公式由原文直接回填，避免模型重写符号或 JSON 转义损坏 LaTeX。
    source_text = paper_text(paper, translate_title_only)
    prefix = "ARXIV_MATH_"
    while prefix in source_text:
        prefix = "_" + prefix
    fragments = {}

    def protect(text):
        def replace(match):
            token = f"{prefix}{len(fragments):04d}"
            fragments[token] = match.group(0)
            return token

        return _MATH_FRAGMENT_RE.sub(replace, text)

    protected = SimpleNamespace(
        title=protect(paper.title),
        summary="" if translate_title_only else protect(paper.summary),
        requirements=_requirements(paper, translate_title_only),
    )
    return protected, fragments


class _MathError(ValueError):
    """仅记录本地核对结果，避免把模型返回的全文写入日志。"""


def _math(text, pattern=_MATH_FRAGMENT_RE):
    return [m.group() for m in pattern.finditer(text)]


def _same_math(source, target, pattern=_MATH_FRAGMENT_RE, fragments=None):
    # 英文的 hp-approximation for L²-projectors 在中文中常先提 L² 投影。
    # 顺序未变时沿用原判，允许译者拆分长句。换序时只比较同一句内的行内符号。
    if _math(source, pattern) == _math(target, pattern):
        return True

    def groups(text):
        result = []
        end = 0
        for match in pattern.finditer(text):
            key = match.group()
            formula = fragments[key] if fragments else key
            if not re.fullmatch(r"(?:\$|\\\()[^$=<>≤≥\n]+(?:\$|\\\))", formula):
                # 独立方程与文献引用等保留原位，不能把符号从它们的一侧移到另一侧。
                result.append(key)
            else:
                if (not result or isinstance(result[-1], str)
                        or re.search(r"[。！？!?；;]|\.(?=\s|$)|\n\s*\n", text[end:match.start()])):
                    result.append(Counter())
                result[-1][key] += 1
            end = match.end()
        return result

    return groups(source) == groups(target)


def _restore_translation_math(translation, fragments, protected=None):
    if fragments:
        prefix = next(iter(fragments)).rsplit("_", 1)[0] + "_"
        tokens = re.compile(re.escape(prefix) + r"\d+")
        # 丢掉或重复占位符意味着原摘要的公式结构已改变，不能静默发布。
        found = Counter(tokens.findall(translation))
        if found != Counter(fragments.keys()):
            missing = [k for k in fragments if k not in found]
            repeated = [k for k, n in found.items() if n > 1]
            unknown = [k for k in found if k not in fragments]
            raise _MathError(f"公式占位符缺失 {missing}，重复 {repeated}，未知编号 {unknown}")
        if protected is not None:
            title, _, abstract = translation.partition("**摘要翻译**:")
            fields = (("标题", protected.title, title), ("摘要", protected.summary, abstract))
            for field, original, translated in fields:
                if not _same_math(original, translated, tokens, fragments):
                    raise _MathError(f"{field}公式错位，原编号 {tokens.findall(original)}，"
                                     f"译文编号 {tokens.findall(translated)}")
        elif list(found) != list(fragments):
            raise _MathError("缺少原句，无法核对公式换序")
        translation = tokens.sub(lambda match: fragments[match.group()], translation)
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", translation):
        raise ValueError("翻译含非法控制字符")
    return translation


def _translation_math_instructions(fragments):
    if not fragments:
        return ""
    # 已改回原版占位符清单，以下为此前符号对照的设计说明。
    # 仅提供小型符号、范数和函数空间帮助判断术语；长方程继续由程序直接回填。
    return (
        "\n\n公式已替换为不需翻译的占位符: " + ", ".join(fragments)
        + ". 每个占位符必须在原句位置完整保留一次, 不得改写、遗漏或重复; "
        "不要另写公式. 程序会用原文逐字符回填."
    )

TRANSLATION_SYSTEM = "你是一位偏微分方程与数值分析方向的学术翻译专家. "

TRANSLATION_TITLE_REQUIREMENTS = """
翻译要求：
1. 翻译对象默认面向偏微分方程与数值分析研究者，而不是面向泛科普读者。
2. 标题翻译要学术、准确、克制，优先使用本领域常见术语，不要写成解释性副标题，也不要为了“顺口”改写定理强度。
3. 原文中的数学对象、方程名、模型名、性质名、方法名要尽量使用稳定译法；拿不准时宁可直译，也不要擅自意译发挥。
4. 不要遗漏限定词，如 global, local, quantitative, asymptotic, sharp, generic, axisymmetric, without swirl, critical, supercritical, conditional, localized, uniform, robust, preasymptotic, high-order, higher-order, high-frequency, high-wavenumber, optimal, quasi-optimal 等。
5. existence、uniqueness、regularity、well-posedness、blow-up、scattering、decay、stability、instability、asymptotics、vanishing viscosity、convergence、error estimate 等术语要准确保留其理论含义，不要弱化。
区分强与弱、连续与离散、协调与非协调、富集与加密、方程与分解、
污染效应与数值色散、先验与后验估计、拟最优与最优、神经算子与算子学习。
Maxwell、Helmholtz、Galerkin、Ritz、Nédélec、Raviart–Thomas、Hilbert、Hodge、de Rham 等人名保留原文。
保留 FEM、GFEM、SGFEM、XFEM、MsFEM、GMsFEM、CEM-GMsFEM、LOD、SLOD、FEEC、DG、HDG、PINN、
FNO、PINO、DeepONet 等缩写及大小写。全称与缩写同时出现时用中文全称和原缩写，单独缩写无需推测或展开。
6. 数学符号、变量名、公式、定理编号、范数记号、函数空间记号应原样保留。任何位于 $...$, $$...$$, \\(...\\), \\[...\\] 中的内容都必须逐字符保留, 不得翻译、改写、简化、重排或替换分隔符。
7. LaTeX 命令必须原样保留, 例如 \\alpha, \\beta, \\nabla, \\partial_t, \\mathbb{R}, \\mathrm{div}, \\lesssim, \\frac{a}{b} 不能被改写成 Unicode 符号、自然语言或其他记法。
8. 只返回标题本身，不要附加注释、解释或评价。
""".strip()

TRANSLATION_ABSTRACT_REQUIREMENTS = """
翻译要求：
1. 摘要翻译必须忠实于原文信息，不要擅自压缩掉假设、范围、否定词、比较对象、数量级、结论强度和适用条件。
2. 作者“证明了什么”要明确译出，不要把 proved, established, showed, validated 等强结论弱化成“讨论了”“研究了”。
3. 若原文涉及主要定理、先验估计、函数空间、误差阶、增长率、缩放、稳定性/不稳定性、爆破/散射等内容，应尽量完整保留，不要翻成空泛综述。数值实验完整保留具体数值、单位、误差范数、自由度、收敛阶、时间、内存、加速倍数、百分比、统计范围及对照方法。区分误差降低比例和速度倍数。
4. 关键术语、方程名、模型名、技术名、函数空间、范数、缩放、误差阶、增长率、公式和符号要尽量保留；如 $L^p$, $H^s$, Sobolev, Besov, Strichartz, Carleman, bootstrap, compactness 等通常不应被模糊化。
5. 任何公式、符号串和 LaTeX 片段都必须按原文逐字符保留, 包括上下标、括号、花括号、分数、积分号、求和号、范数、导数、希腊字母和分隔符。不要把 $u_t + \\Delta u = 0$ 改写成中文描述, 也不要把 \\alpha 改成 α。
6. 若原文包含显示公式或多处行内公式, 译文中必须继续保留同样的公式片段; 你只能翻译公式外的人类语言部分, 不能改动公式内部任何字符。
7. 如果原文句子很长，可以拆成更自然的中文句子，但不要改变逻辑关系，不要把条件和结论翻串，也不要把 conjecture、heuristic、formal、conditional 说成严格定理。
8. 语气保持学术摘要风格，避免口语化、宣传化，也不要额外加入解释、评论或推测。
""".strip()

DOMAIN_REQUIREMENTS = {
    "finite_element": (
        "保留试探空间、检验空间、次数、网格条件、稳定性和 inf-sup 条件、误差常数依赖。"
        "区分逼近、离散、代数、积分和舍入误差，区分理论收敛阶与实验收敛阶。"
    ),
    "multiscale": (
        "区分粗细尺度及空间、理想与局部化构造、校正与插值、局部与全局谱问题、辅助空间和富集空间。"
        "保留微观参数、过采样层数、尺度分离、对比度和衰减假设，不扩大鲁棒性适用范围。"
    ),
    "enrichment": (
        "保留富集构造、拟合与非拟合、跳跃条件、整体与分片正则性、奇性、近线性相关性。"
        "区分矩阵条件数和缩放条件数、理论稳定性和浮点计算稳定性。"
    ),
    "maxwell": (
        "区分时域、时谐、特征值与散射问题，连续、离散和弱意义下的无散与正交条件。"
        "保留边界迹、旋度、散度、正合序列、交换性、网格与波数的分辨率条件、各项波数幂次。"
        "不可把能量估计改写为其他范数估计，不混淆相位误差与污染误差。"
    ),
    "learning": (
        "区分求解单一 PDE 与学习参数化解算子、训练/逼近/优化/泛化误差、训练与推理成本、"
        "同分布与分布外测试。残差小不直接等于解误差小，实验范围不得扩大。"
    ),
}


def _requirements(paper, title_only):
    groups, terms = glossary(paper_text(paper, title_only))
    parts = [TRANSLATION_TITLE_REQUIREMENTS]
    if not title_only:
        parts.append(TRANSLATION_ABSTRACT_REQUIREMENTS)
        parts.extend(DOMAIN_REQUIREMENTS[g] for g in groups if g in DOMAIN_REQUIREMENTS)
    if terms:
        parts.append(terms)
    return "\n\n".join(parts)


class StructuredTitleTranslation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    chinese_title: str = Field(
        description="面向有限元、多尺度方法与偏微分方程读者的中文标题翻译, 只返回标题文本本身。若标题中出现任何公式、LaTeX 命令、变量名或符号片段, 必须逐字符原样保留。"
    )

    @field_validator("chinese_title", mode="before")
    @classmethod
    def normalize_title(cls, value):
        text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
        if not text:
            raise ValueError("中文标题不能为空")
        return text


class StructuredAbstractTranslation(StructuredTitleTranslation):
    abstract_translation: str = Field(
        description="论文摘要的完整中文翻译, 保持原文的学术语气和信息, 尽量保留假设、结论强度、函数空间、公式与术语。所有公式和 LaTeX 片段都必须逐字符原样保留。"
    )

    @field_validator("abstract_translation", mode="before")
    @classmethod
    def normalize_abstract(cls, value):
        text = str(value or "").replace("\r\n", "\n").strip()
        if not text:
            raise ValueError("摘要翻译不能为空")
        return text


def _render_title_translation(result: StructuredTitleTranslation):
    return f"**中文标题**: {result.chinese_title}"


def _render_abstract_translation(result: StructuredAbstractTranslation):
    return (
        f"**中文标题**: {result.chinese_title}\n\n"
        f"**摘要翻译**: {result.abstract_translation}"
    )


def _build_translation_messages(paper, translate_title_only=False):
    rules = getattr(paper, "requirements", None) or _requirements(paper, translate_title_only)
    if translate_title_only:
        prompt = (
            "请严格按照给定的结构化 schema 返回翻译结果。\n\n"
            f"{rules}\n\n"
            "请将以下英文论文标题翻译成中文。\n\n"
            f"论文标题: {paper.title}\n"
        )
    else:
        prompt = (
            "请严格按照给定的结构化 schema 返回翻译结果。\n\n"
            f"{rules}\n\n"
            "请将以下英文论文标题和摘要翻译成中文。\n\n"
            f"论文标题: {paper.title}\n"
            f"摘要: {paper.summary}\n"
        )
    return [
        {"role": "system", "content": TRANSLATION_SYSTEM + "请严格遵守返回 schema. "},
        {"role": "user", "content": prompt},
    ]


def _build_translation_fallback_prompt(paper, translate_title_only=False):
    rules = getattr(paper, "requirements", None) or _requirements(paper, translate_title_only)
    if translate_title_only:
        return f"""
            {rules}

            请将以下英文标题翻译成中文：

            论文标题: {paper.title}

            请提供：
            1. 标题的中文翻译

            格式：
            **中文标题**: [翻译后的标题]
            """
    return f"""
            {rules}

            请将以下英文摘要翻译成中文：

            论文标题: {paper.title}
            摘要: {paper.summary}

            请提供：
            1. 标题的中文翻译
            2. 摘要的中文翻译（保持原文的学术表达风格）

            格式：
            **中文标题**: [翻译后的标题]

            **摘要翻译**: [翻译后的摘要]
            """


def consistent_math(text, paper, title_only=False):
    # 按字段复核缓存与回填成品，避免模型额外补写一份原公式或产生未知编号。
    if not valid_translation(text, title_only):
        return False
    title, _, abstract = text.partition("**摘要翻译**:")
    source = paper_text(paper, title_only)
    tokens = r"_*ARXIV_MATH_\d+"
    return (text.count("**中文标题**:") == 1 and text.count("**摘要翻译**:") == int(not title_only)
            and re.findall(tokens, text) == re.findall(tokens, source)
            and _same_math(paper.title, title)
            and _same_math("" if title_only else paper.summary, abstract))


def translation_key(paper, title_only=False):
    source = paper_text(paper, title_only)
    return f"{paper.get_short_id()}:{TRANSLATION_SCHEMA_VERSION}:{fingerprint(AI_PROVIDER, AI_MODEL, source, glossary(source))}"


def valid_translation(text, title_only=False):
    """拒绝空返回、错误占位与只有标题的摘要翻译。"""
    if not isinstance(text, str) or "**翻译出错**" in text:
        return False
    if not re.search(r"^\*\*中文标题\*\*:[ \t]*\S", text, re.M):
        return False
    return title_only or bool(re.search(r"^\*\*摘要翻译\*\*:\s*\S", text, re.M))



def translate_abstract_with_deepseek(paper, translate_title_only=False, use_cache=True):
    """使用DeepSeek API翻译论文摘要"""
    cache_id = translation_key(paper, translate_title_only)

    if use_cache:
        cached = get_cached_translation(cache_id, title_only=translate_title_only)
        if cached is not None and consistent_math(cached, paper, translate_title_only):
            add_metrics(cache_hits=1)
            cache_type = "标题" if translate_title_only else "摘要"
            logger.info(f"[缓存命中] {cache_type}翻译: {paper.title}")
            return cached
        if translate_title_only and getattr(paper, "summary", None):
            # 主题变化导致只需标题时，已核验的完整翻译也可直接供给标题。
            full = get_cached_translation(translation_key(paper), title_only=False)
            if full and consistent_math(full, paper):
                add_metrics(cache_hits=1)
                return full.partition("**摘要翻译**:")[0].strip()
    # 纯中文或纯符号材料无需模型重新转写，英文缩写或不确定情形仍照常翻译。
    raw = paper_text(paper, translate_title_only)
    if raw.strip() and not re.search(r"[^\u3400-\u9fff\s。，！？；、：《》（）0-9.，-]", _MATH_FRAGMENT_RE.sub("", raw)):
        copied = f"**中文标题**: {paper.title}"
        if not translate_title_only:
            copied += f"\n\n**摘要翻译**: {paper.summary}"
        if consistent_math(copied, paper, translate_title_only):
            add_metrics(local_translations=1)
            return copied

    try:
        protected_paper, math_fragments = _protect_translation_math(paper, translate_title_only)
        math_instructions = _translation_math_instructions(math_fragments)
        usage = {}
        if translate_title_only:
            logger.info(f"正在翻译标题: {paper.title}")
        else:
            logger.info(f"正在翻译摘要: {paper.title}")

        try:
            messages = _build_translation_messages(protected_paper, translate_title_only=translate_title_only)
            messages[-1]["content"] += math_instructions
            if translate_title_only:
                structured, usage = get_ai_client().structured_chat_completion_with_usage(
                    messages=messages,
                    response_model=StructuredTitleTranslation,
                    json_schema_prompt=True,
                )
                translation = _render_title_translation(structured)
            else:
                structured, usage = get_ai_client().structured_chat_completion_with_usage(
                    messages=messages,
                    response_model=StructuredAbstractTranslation,
                    json_schema_prompt=True,
                )
                translation = _render_abstract_translation(structured)
            translation = _restore_translation_math(translation, math_fragments, protected_paper)
            if not consistent_math(translation, paper, translate_title_only):
                raise ValueError("译文与原文的公式不一致")
        except (AIConfigurationError, AITransientError):
            raise
        except Exception as structured_error:
            reason = structured_error if isinstance(structured_error, _MathError) else type(structured_error).__name__
            logger.warning("结构化翻译失败，将回退到普通文本模式: %s", reason)
            prompt = _build_translation_fallback_prompt(protected_paper, translate_title_only=translate_title_only)
            prompt += math_instructions
            translation = get_ai_client().chat_completion(
                messages=[
                    {"role": "system", "content": TRANSLATION_SYSTEM},
                    {"role": "user", "content": prompt},
                ]
            )
            translation = _restore_translation_math(translation, math_fragments, protected_paper)
            if not consistent_math(translation, paper, translate_title_only):
                raise ValueError("翻译缺少中文标题、完整摘要或公式不一致")

        # 提取翻译后的标题用于日志
        translated_title = ""
        if "**中文标题**:" in translation:
            for line in translation.split('\n'):
                if line.startswith("**中文标题**:"):
                    translated_title = line.replace("**中文标题**:", "").strip()
                    break

        log_title = translated_title if translated_title else paper.title

        if translate_title_only:
            logger.info(f"标题翻译完成: {log_title}")
        else:
            logger.info(f"摘要翻译完成: {log_title}")

        if usage:
            logger.info(
                "翻译Token用量: 输入=%s, 输出=%s, 总计=%s",
                usage.get("prompt_tokens", 0),
                usage.get("completion_tokens", 0),
                usage.get("total_tokens", 0),
            )
        
        if use_cache:
            cache_translation(cache_id, translation, title_only=translate_title_only)
        return translation
    except (AIConfigurationError, AITransientError):
        raise
    except Exception as e:
        if translate_title_only:
            logger.error(f"翻译标题失败 {paper.title}: {str(e)}")
        else:
            logger.error(f"翻译摘要失败 {paper.title}: {str(e)}")
        return f"**翻译出错**: {str(e)}"
