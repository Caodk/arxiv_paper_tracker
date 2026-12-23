# config.py - 配置文件

import ast
import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import threading
import time
from pathlib import Path

import instructor
from dotenv import load_dotenv
from litellm import completion

load_dotenv()

logger = logging.getLogger(__name__)


def _get_optional_int(name):
    value = os.getenv(name)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except ValueError:
        logger.warning("环境变量 %s 不是有效整数，将忽略: %s", name, value)
        return None


def _get_analysis_max_tokens():
    # DeepSeek 非思考模式默认只输出 8K，长篇导读的公式和 JSON 转义也占用输出额度。
    limit = _get_optional_int("ANALYSIS_MAX_TOKENS")
    if limit is None:
        return 65_536
    if not 1 <= limit <= 384 * 1024:
        logger.warning("ANALYSIS_MAX_TOKENS 超出 DeepSeek 支持的范围 1–393216，使用 65536")
        return 65_536
    return limit


_BOOL_TRUE = {"1", "true", "yes", "on"}
_BOOL_FALSE = {"0", "false", "no", "off"}
_BOOL_ALL = _BOOL_TRUE | _BOOL_FALSE


def _parse_bool_env(name, raw_value):
    normalized = str(raw_value).strip().lower()
    if normalized in _BOOL_TRUE:
        return True
    if normalized in _BOOL_FALSE:
        return False
    logger.warning("环境变量 %s 的值 '%s' 不是有效布尔值 (支持: %s)，将使用默认值", name, raw_value, "/".join(sorted(_BOOL_ALL)))
    return None


def _get_bool_env(name, default="off"):
    value = os.getenv(name)
    if value in (None, ""):
        return _parse_bool_env(name, default) or False
    result = _parse_bool_env(name, value)
    if result is None:
        return _parse_bool_env(name, default) or False
    return result


def _get_optional_bool_env(name):
    value = os.getenv(name)
    if value in (None, ""):
        return None
    return _parse_bool_env(name, value)


DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
GLM_API_KEY = os.getenv("GLM_API_KEY")
QWEN_API_KEY = os.getenv("QWEN_API_KEY")
DOUBAO_API_KEY = os.getenv("DOUBAO_API_KEY")
DOUBAO_API_BASE = os.getenv("DOUBAO_API_BASE")
KIMI_API_KEY = os.getenv("KIMI_API_KEY")
KIMI_API_BASE = os.getenv("KIMI_API_BASE")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
SILICONFLOW_API_KEY = os.getenv("SILICONFLOW_API_KEY")
NVIDIA_NIM_API_KEY = os.getenv("NVIDIA_NIM_API_KEY") or os.getenv("NVIDIA_API_KEY")
NVIDIA_NIM_API_BASE = os.getenv("NVIDIA_NIM_API_BASE") or os.getenv("NVIDIA_API_BASE")
CUSTOM_API_BASE = os.getenv("CUSTOM_API_BASE")
CUSTOM_API_KEY = os.getenv("CUSTOM_API_KEY")
AI_PROVIDER = os.getenv("AI_PROVIDER", "qwen")
AI_MODEL = os.getenv("AI_MODEL", "qwen-turbo")
ANALYSIS_THINKING_MODE = _get_optional_bool_env("ANALYSIS_THINKING_MODE")
ANALYSIS_THINKING_MODEL = os.getenv("ANALYSIS_THINKING_MODEL")
ANALYSIS_THINKING_BUDGET = _get_optional_int("ANALYSIS_THINKING_BUDGET")
ANALYSIS_THINKING_EFFORT = os.getenv("ANALYSIS_THINKING_EFFORT")
ANALYSIS_CLEANUP_ENABLED = _get_bool_env("ANALYSIS_CLEANUP_ENABLED", "off")
ANALYSIS_CLEANUP_PROVIDER = os.getenv("ANALYSIS_CLEANUP_PROVIDER") or AI_PROVIDER
ANALYSIS_CLEANUP_MODEL = os.getenv("ANALYSIS_CLEANUP_MODEL") or AI_MODEL
ANALYSIS_CLEANUP_THINKING_MODE = _get_bool_env("ANALYSIS_CLEANUP_THINKING_MODE", "off")
AI_REQUEST_TIMEOUT = int(os.getenv("AI_REQUEST_TIMEOUT", "120"))
ANALYSIS_REQUEST_TIMEOUT = int(os.getenv("ANALYSIS_REQUEST_TIMEOUT", "600"))
ANALYSIS_MAX_TOKENS = _get_analysis_max_tokens()
STRUCTURED_MAX_RETRIES = int(os.getenv("STRUCTURED_MAX_RETRIES", "1"))
SMTP_SERVER = os.getenv("SMTP_SERVER")
SMTP_PORT = int(os.getenv("SMTP_PORT", "").strip() or "587")
SMTP_USERNAME = os.getenv("SMTP_USERNAME")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
EMAIL_FROM = os.getenv("EMAIL_FROM")
EMAIL_TO = [email.strip() for email in os.getenv("EMAIL_TO", "").split(",") if email.strip()]

PAPERS_DIR = Path("./papers")
RESULTS_DIR = Path("./results")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_DIR = Path(os.getenv("LOG_DIR", "./logs"))
LOG_FILE = os.getenv("LOG_FILE", "arxiv_tracker.log")
LOG_MAX_BYTES = int(os.getenv("LOG_MAX_BYTES", "5242880"))
LOG_BACKUP_COUNT = int(os.getenv("LOG_BACKUP_COUNT", "5"))

# 以集合去重但保留配置顺序，避免同一公告被重复抓取。
MATH_CATEGORIES = ("math.NA", "math.AP")
CATEGORIES = list(dict.fromkeys(
    cat.strip() for cat in (os.getenv("ARXIV_CATEGORIES") or ",".join(MATH_CATEGORIES)).split(",")
    if cat.strip()
))
MAX_PAPERS = int(os.getenv("MAX_PAPERS", "150"))
SEARCH_DAYS = int(os.getenv("SEARCH_DAYS", "2"))

default_priority_topics = [
    "Maxwell方程", "Helmholtz方程", "多尺度方法", "广义多尺度有限元方法", "局部正交分解",
    "LOD", "均匀化理论", "污染效应", "色散分析", "广义有限元", "扩展有限元",
    "电磁", "界面问题", "角点奇性", "裂纹扩散",
]

default_secondary_topics = [
    "有限元外微分", "Helmholtz分解", "离散De Rham", "旋度", "散度", "曲面偏微分方程数值解",
    "Trefftz方法", "间断有限元", "高波数", "高对比", "保结构", "PINN", "算子学习",
]


def _topics(name, defaults):
    # GitHub 未配置时传入空串，结尾的竖线也不应生成空主题。
    topics = [t.strip() for t in os.getenv(name, "").split("|") if t.strip()]
    return list(dict.fromkeys(topics)) or defaults


PRIORITY_TOPICS = _topics("PRIORITY_TOPICS", default_priority_topics)
SECONDARY_TOPICS = _topics("SECONDARY_TOPICS", default_secondary_topics)

PRIORITY_ANALYSIS_DELAY = int(os.getenv("PRIORITY_ANALYSIS_DELAY", "3"))
SECONDARY_ANALYSIS_DELAY = int(os.getenv("SECONDARY_ANALYSIS_DELAY", "2"))
MAX_THREADS = int(os.getenv("MAX_THREADS", "5"))

EMAIL_SUBJECT_PREFIX = os.getenv("EMAIL_SUBJECT_PREFIX", "ArXiv论文分析报告")

STRUCTURED_MODE_MAP = {
    "json": instructor.Mode.JSON,
    "tools": instructor.Mode.TOOLS,
    "tools_strict": instructor.Mode.TOOLS_STRICT,
}

PROVIDER_CONFIG = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "api_key": DEEPSEEK_API_KEY,
        "thinking_support": "deepseek_thinking",
        "default_thinking_model": "deepseek-v4-pro",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "api_key": OPENAI_API_KEY,
        "thinking_support": "model",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "glm": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4/",
        "api_key": GLM_API_KEY,
        "thinking_support": "model",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "qwen": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key": QWEN_API_KEY,
        "thinking_support": "enable_thinking",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "doubao": {
        "base_url": DOUBAO_API_BASE or "https://ark.cn-beijing.volces.com/api/v3",
        "api_key": DOUBAO_API_KEY,
        "thinking_support": "model",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "kimi": {
        "base_url": KIMI_API_BASE or "https://api.moonshot.cn/v1",
        "api_key": KIMI_API_KEY,
        "thinking_support": "model",
        "default_thinking_model": "kimi-k2-thinking",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": OPENROUTER_API_KEY,
        "thinking_support": "reasoning",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "siliconflow": {
        "base_url": "https://api.siliconflow.cn/v1",
        "api_key": SILICONFLOW_API_KEY,
        "thinking_support": "model",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "nvidia_nim": {
        "base_url": NVIDIA_NIM_API_BASE or "https://integrate.api.nvidia.com/v1",
        "api_key": NVIDIA_NIM_API_KEY,
        "thinking_support": "model",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
    "custom": {
        "base_url": CUSTOM_API_BASE,
        "api_key": CUSTOM_API_KEY,
        "thinking_support": "model",
        "structured_mode": "json",
        "litellm_provider": "openai",
    },
}

PROVIDER_API_KEY_HINTS = {
    "deepseek": ["DEEPSEEK_API_KEY"],
    "openai": ["OPENAI_API_KEY"],
    "glm": ["GLM_API_KEY"],
    "qwen": ["QWEN_API_KEY"],
    "doubao": ["DOUBAO_API_KEY"],
    "kimi": ["KIMI_API_KEY"],
    "openrouter": ["OPENROUTER_API_KEY"],
    "siliconflow": ["SILICONFLOW_API_KEY"],
    "nvidia_nim": ["NVIDIA_NIM_API_KEY", "NVIDIA_API_KEY"],
    "custom": ["CUSTOM_API_KEY"],
}


def _read_attr_or_key(obj, name, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _coerce_text_block(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            text = _read_attr_or_key(item, "text")
            if text:
                parts.append(str(text))
                continue
            content = _read_attr_or_key(item, "content")
            if content:
                parts.append(str(content))
                continue
            parts.append(str(item))
        return "\n".join(part for part in parts if part).strip()
    return str(value)


class AIConfigurationError(ValueError):
    """明确的鉴权或余额问题。继续在每篇论文里重试只会增加无效请求。"""

    def __init__(self, message, reason="ai_credentials"):
        self.reason = reason
        super().__init__(message)


class AITransientError(RuntimeError):
    """网络或服务故障已用完本轮重试，不再把相同材料换一种格式重发。"""


class AIInputTooLarge(RuntimeError):
    """原请求不适合原样重试，交给 PDF 分段处理。"""


class AIImageUnsupported(RuntimeError):
    """视觉能力不可用时必须保留材料覆盖范围。"""


class AIOutputTruncated(ValueError):
    """不允许把截断的正文当成已经完成的导读。"""


# 只记录本次运行的调用开销。进度恢复不会把上一个 runner 的用量重复计入。
_RUNTIME_LOCK = threading.Lock()
_METRICS = Counter()
_COOLDOWNS = {}
_DEADLINE = None


def start_runtime(seconds=None):
    global _DEADLINE
    with _RUNTIME_LOCK:
        _METRICS.clear()
        _DEADLINE = time.monotonic() + seconds if seconds is not None else None


def time_remaining():
    return float("inf") if _DEADLINE is None else _DEADLINE - time.monotonic()


def add_metrics(**counts):
    with _RUNTIME_LOCK:
        _METRICS.update(counts)


def runtime_metrics():
    with _RUNTIME_LOCK:
        return dict(_METRICS)


def _retry_seconds(exc):
    headers = getattr(getattr(exc, "response", None), "headers", None) or getattr(exc, "headers", {}) or {}
    value = headers.get("Retry-After") or headers.get("retry-after")
    if not value:
        return 0
    try:
        return max(0, float(value))
    except (TypeError, ValueError):
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return 0


def _wait_for_model(key):
    # 只共享当前服务商和模型的冷却时间，不占用 arXiv 的访问锁。
    with _RUNTIME_LOCK:
        delay = _COOLDOWNS.get(key, 0) - time.monotonic()
    if delay > 0:
        if delay > min(300, time_remaining()):
            raise AITransientError("模型仍在冷却，留待补跑")
        time.sleep(delay)


def _check_finish(response):
    choices = _read_attr_or_key(response, "choices", []) or []
    if choices and _read_attr_or_key(choices[0], "finish_reason") in {"length", "max_tokens"}:
        raise AIOutputTruncated("模型输出被截断")



def permanent_ai_error(exc):
    # 模型服务商的普通 429 为临时限流。仅明确的余额/配额耗尽或鉴权失败触发早期提醒。
    status = getattr(exc, "status_code", None)
    code = str(getattr(exc, "code", "") or "").lower()
    message = str(exc).lower()
    if status == 402 or code == "insufficient_quota" or any(
            part in message for part in ("insufficient_quota", "insufficient balance", "insufficient credits",
                                         "billing_hard_limit_reached", "余额不足", "额度已用尽")):
        return AIConfigurationError("模型服务余额或配额不足", "ai_quota")
    if status == 401 or code == "invalid_api_key" or any(
            part in message for part in ("invalid_api_key", "invalid api key", "incorrect api key provided",
                                         "authentication fails", "api key is invalid")):
        return AIConfigurationError("模型服务鉴权失败")
    return None


class AIClient:
    def __init__(self, provider=None, model=None):
        requested_provider = provider or AI_PROVIDER
        requested_model = model or AI_MODEL

        self.provider = requested_provider
        self.model = requested_model

        if self.provider not in PROVIDER_CONFIG:
            raise AIConfigurationError(f"不支持的AI提供商: {self.provider}")

        self.provider_config = PROVIDER_CONFIG[self.provider]
        self._validate_provider_credentials()
        self.thinking_support = self.provider_config["thinking_support"]
        self.completion_fn = completion

    def _looks_like_prefixed_route_model(self, model_name):
        normalized = str(model_name or "").strip().lower()
        if not normalized or "/" not in normalized:
            return False
        prefixed_route_prefixes = (
            "qwen/",
            "openai/",
            "anthropic/",
            "google/",
            "mistralai/",
            "deepseek/",
            "meta/",
            "meta-llama/",
            "x-ai/",
            "moonshotai/",
            "nvidia/",
        )
        return normalized.startswith(prefixed_route_prefixes)

    def _validate_provider_credentials(self):
        api_key = self.provider_config.get("api_key")
        if isinstance(api_key, str) and api_key.strip():
            return

        hint_names = PROVIDER_API_KEY_HINTS.get(self.provider, [])
        hint_message = " / ".join(hint_names) if hint_names else "对应 API_KEY"
        error_message = f"AI 提供商 {self.provider} 缺少 API Key，请配置环境变量: {hint_message}"

        if self.provider == "qwen" and self._looks_like_prefixed_route_model(self.model):
            error_message += (
                "；检测到模型名使用前缀路由格式（例如 qwen/...）。"
                "这通常不是 DashScope 直连模型名。"
                "请显式选择服务商："
                "AI_PROVIDER=nvidia_nim 并配置 NVIDIA_NIM_API_KEY 或 NVIDIA_API_KEY，"
                "或 AI_PROVIDER=openrouter 并配置 OPENROUTER_API_KEY，"
                "或将 AI_MODEL 改为 qwen-plus 等 DashScope 模型并配置 QWEN_API_KEY。"
            )

        raise AIConfigurationError(error_message)

    def chat_completion(self, messages, thinking_mode=False, **kwargs):
        content, _, _ = self._do_chat_completion(messages, thinking_mode=thinking_mode, **kwargs)
        return content

    def chat_completion_with_usage(self, messages, thinking_mode=False, return_response_state=False, **kwargs):
        content, usage, response_state = self._do_chat_completion(messages, thinking_mode=thinking_mode, **kwargs)
        if return_response_state:
            return content, usage, response_state
        return content, usage

    def structured_chat_completion_with_usage(
        self,
        messages,
        response_model,
        thinking_mode=False,
        return_response_state=False,
        json_schema_prompt=False,
        **kwargs,
    ):
        result, usage, response_state = self._do_chat_completion(
            messages,
            thinking_mode=thinking_mode,
            response_model=response_model,
            structured=True,
            json_schema_prompt=json_schema_prompt,
            **kwargs,
        )
        if return_response_state:
            return result, usage, response_state
        return result, usage

    def _looks_like_thinking_model(self, model_name):
        if not model_name:
            return False
        normalized = model_name.lower()
        if normalized.startswith(("o1", "o3", "o4")):
            return True
        markers = ("reasoner", "reasoning", "thinking", "r1", "qwq")
        return any(marker in normalized for marker in markers)

    def get_analysis_request_config(self, thinking_mode=False):
        if thinking_mode is None:
            thinking_mode = ANALYSIS_THINKING_MODE

        config = {
            "provider": self.provider,
            "effective_model": self.model,
            "thinking_requested": bool(thinking_mode),
            "thinking_applied": False,
            "thinking_support": self.thinking_support,
            "thinking_budget": None,
            "thinking_effort": None,
            "extra_body": {},
            "reasoning": None,
            "reasoning_effort": None,
            "litellm_provider": self.provider_config.get("litellm_provider", "openai"),
            "structured_mode": self.provider_config.get("structured_mode", "json"),
        }

        if not thinking_mode:
            if self.thinking_support == "enable_thinking":
                # Qwen3 系列默认可能启用思考；普通模式必须显式关闭，避免配置与实际请求不一致。
                config["extra_body"]["enable_thinking"] = False
            if self.thinking_support == "deepseek_thinking" and self.model.startswith(("deepseek-v4", "deepseek-flash")):
                config["extra_body"]["thinking"] = {"type": "disabled"}
            return config

        thinking_model = ANALYSIS_THINKING_MODEL
        default_thinking_model = self.provider_config.get("default_thinking_model")

        if self.thinking_support == "enable_thinking":
            config["thinking_applied"] = True
            config["effective_model"] = thinking_model or self.model
            if not thinking_model or thinking_model == self.model:
                config["extra_body"]["enable_thinking"] = True
                if ANALYSIS_THINKING_BUDGET is not None:
                    config["extra_body"]["thinking_budget"] = ANALYSIS_THINKING_BUDGET
            elif ANALYSIS_THINKING_BUDGET is not None:
                config["extra_body"]["thinking_budget"] = ANALYSIS_THINKING_BUDGET
            config["thinking_budget"] = ANALYSIS_THINKING_BUDGET
            return config

        if self.thinking_support == "reasoning":
            config["thinking_applied"] = True
            config["effective_model"] = thinking_model or self.model
            reasoning = {"enabled": True}
            if ANALYSIS_THINKING_EFFORT:
                reasoning["effort"] = ANALYSIS_THINKING_EFFORT
                config["thinking_effort"] = ANALYSIS_THINKING_EFFORT
            if ANALYSIS_THINKING_BUDGET is not None:
                reasoning["max_tokens"] = ANALYSIS_THINKING_BUDGET
                config["thinking_budget"] = ANALYSIS_THINKING_BUDGET
            config["reasoning"] = reasoning
            return config

        if self.thinking_support == "deepseek_thinking":
            config["thinking_applied"] = True
            config["effective_model"] = thinking_model or default_thinking_model or self.model
            config["extra_body"]["thinking"] = {"type": "enabled"}
            config["reasoning_effort"] = ANALYSIS_THINKING_EFFORT or "high"
            config["thinking_effort"] = config["reasoning_effort"]
            return config

        if self.thinking_support == "model":
            effective_model = thinking_model or default_thinking_model
            if not effective_model and self._looks_like_thinking_model(self.model):
                effective_model = self.model
            if effective_model:
                config["thinking_applied"] = True
                config["effective_model"] = effective_model
            return config

        return config

    def _create_kwargs(self, messages, request_config, kwargs):
        create_kwargs = {
            "model": request_config["effective_model"],
            "messages": messages,
            "api_key": self.provider_config["api_key"],
            "base_url": self.provider_config["base_url"],
            "custom_llm_provider": request_config["litellm_provider"],
            "timeout": AI_REQUEST_TIMEOUT,
            "num_retries": 0,  # 在同一层统一退避，避免 SDK 重试再乘上业务重试。
            **kwargs,
        }
        if request_config["extra_body"]:
            create_kwargs["extra_body"] = request_config["extra_body"]
        if request_config["reasoning"]:
            create_kwargs["reasoning"] = request_config["reasoning"]
        if request_config.get("reasoning_effort"):
            create_kwargs["reasoning_effort"] = request_config["reasoning_effort"]
        return create_kwargs

    def _build_structured_json_messages(self, messages, response_model):
        schema = response_model.model_json_schema()
        schema_text = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
        instruction = (
            "你必须只返回一个可被 JSON.parse 解析的 JSON object, 不要使用 Markdown 代码块, 不要添加解释文字。"
            "JSON 必须严格符合以下 schema, 不得省略必需字段, 不得添加 schema 外字段。\n\n"
            f"{schema_text}"
        )
        structured_messages = list(messages)
        if structured_messages and structured_messages[0].get("role") == "system":
            structured_messages[0] = {
                **structured_messages[0],
                "content": f"{structured_messages[0].get('content', '')}\n\n{instruction}",
            }
        else:
            structured_messages.insert(0, {"role": "system", "content": instruction})
        return structured_messages

    def _is_response_format_unsupported_error(self, error_message):
        normalized = (error_message or "").lower()
        return "response_format" in normalized and any(
            keyword in normalized
            for keyword in ["unsupported", "not support", "unknown parameter", "unrecognized", "invalid parameter"]
        )

    def _is_thinking_unsupported_error(self, error_message):
        normalized = (error_message or "").lower()
        if "json_invalid" in normalized or "validation error for structuredpaperanalysis" in normalized:
            return False
        keywords = [
            "unsupported",
            "not support",
            "does not support",
            "unknown parameter",
            "unrecognized request argument",
            "invalid parameter",
            "invalid_request_error",
            "enable_thinking",
            "model not found",
            "no such model",
        ]
        return any(keyword in normalized for keyword in keywords)

    def _usage_to_dict(self, usage):
        if not usage:
            return {}
        prompt_tokens = _read_attr_or_key(usage, "prompt_tokens", 0) or 0
        completion_tokens = _read_attr_or_key(usage, "completion_tokens", 0) or 0
        total_tokens = _read_attr_or_key(usage, "total_tokens", 0) or 0
        usage_dict = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }
        reasoning_tokens = _read_attr_or_key(_read_attr_or_key(usage, "completion_tokens_details"), "reasoning_tokens")
        if reasoning_tokens is not None:
            usage_dict["reasoning_tokens"] = reasoning_tokens
        return usage_dict

    def _extract_reasoning_content(self, response):
        choices = _read_attr_or_key(response, "choices", []) or []
        if not choices:
            return ""
        message = _read_attr_or_key(choices[0], "message")
        reasoning_content = _read_attr_or_key(message, "reasoning_content")
        return _coerce_text_block(reasoning_content).strip()

    def _extract_content_and_usage(self, response):
        choices = _read_attr_or_key(response, "choices", []) or []
        if not choices:
            return "", {}
        message = _read_attr_or_key(choices[0], "message")
        content = _coerce_text_block(_read_attr_or_key(message, "content")).strip()
        usage = self._usage_to_dict(_read_attr_or_key(response, "usage"))
        return content, usage

    def _normalize_json_candidate(self, text):
        candidate = (text or "").strip()
        if not candidate:
            return ""
        if candidate.startswith("```"):
            fence_match = re.search(r"```(?:json)?\s*(.*?)```", candidate, re.S)
            if fence_match:
                candidate = fence_match.group(1).strip()
        if candidate[:1] in "{[":
            return candidate
        match = re.search(r"(\{.*\}|\[.*\])", candidate, re.S)
        if match:
            return match.group(1).strip()
        return ""

    def _parse_structured_response(self, response_model, response):
        _check_finish(response)
        choices = _read_attr_or_key(response, "choices", []) or []
        if not choices:
            raise ValueError("结构化响应为空")
        message = _read_attr_or_key(choices[0], "message")
        content = _coerce_text_block(_read_attr_or_key(message, "content")).strip()
        reasoning_content = _coerce_text_block(_read_attr_or_key(message, "reasoning_content")).strip()
        candidates = []
        normalized_content = self._normalize_json_candidate(content)
        if normalized_content:
            candidates.append(normalized_content)
        normalized_reasoning = self._normalize_json_candidate(reasoning_content)
        if normalized_reasoning and normalized_reasoning not in candidates:
            candidates.append(normalized_reasoning)
        if not candidates:
            raise ValueError("结构化响应中没有可解析的 JSON 内容")

        last_error = None
        for candidate in candidates:
            try:
                return response_model.model_validate_json(candidate)
            except Exception as e:
                last_error = e
        if last_error is not None:
            raise last_error
        raise ValueError("结构化响应解析失败")

    def _build_synthetic_response_state(
        self,
        request_config,
        fallback_used=False,
        fallback_reason=None,
        reasoning_content_present=False,
    ):
        return {
            "provider": request_config["provider"],
            "effective_model": request_config["effective_model"],
            "thinking_requested": request_config["thinking_requested"],
            "thinking_applied": request_config["thinking_applied"],
            "thinking_budget": request_config["thinking_budget"],
            "thinking_effort": request_config["thinking_effort"],
            "fallback_used": bool(fallback_used),
            "fallback_reason": fallback_reason or "",
            "reasoning_content_present": bool(reasoning_content_present),
            "reasoning_content_length": 0,
            "structured_output_mode": request_config.get("structured_mode"),
        }

    def _extract_structured_candidate_from_error_message(self, error_message):
        text = error_message or ""
        for field_name in ("content", "reasoning_content"):
            # 支持单引号或双引号包裹; 内容允许 \X 转义, 或非开引号的字符
            # (?!\1). 用负向先行断言避免匹配开引号本身, 比 [^'] 更稳健
            pattern = rf"""{field_name}=(['"])((?:\\.|(?!\1).)*)\1"""
            for match in re.finditer(pattern, text, re.S):
                quote = match.group(1)
                encoded = match.group(2)
                try:
                    value = ast.literal_eval(quote + encoded + quote)
                except Exception:
                    value = encoded
                candidate = self._normalize_json_candidate(value)
                if candidate:
                    return candidate, field_name == "reasoning_content"
        return "", False

    def _recover_structured_result_from_error_message(
        self,
        response_model,
        request_config,
        error_message,
        fallback_used=False,
        fallback_reason=None,
    ):
        candidate, from_reasoning = self._extract_structured_candidate_from_error_message(error_message)
        if not candidate:
            raise ValueError("异常信息中没有可恢复的结构化 JSON")
        result = response_model.model_validate_json(candidate)
        response_state = self._build_synthetic_response_state(
            request_config,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            reasoning_content_present=from_reasoning,
        )
        return result, {}, response_state

    def _recover_structured_result_from_raw(
        self,
        create_kwargs,
        response_model,
        request_config,
        fallback_used=False,
        fallback_reason=None,
    ):
        response = self.completion_fn(**create_kwargs)
        result = self._parse_structured_response(response_model, response)
        usage = self._usage_to_dict(_read_attr_or_key(response, "usage"))
        response_state = self._build_response_state(
            request_config,
            response,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
        )
        return result, usage, response_state

    def _build_response_state(self, request_config, response, fallback_used=False, fallback_reason=None):
        reasoning_content = self._extract_reasoning_content(response)
        returned_model = _read_attr_or_key(response, "model")
        return {
            "provider": request_config["provider"],
            "effective_model": returned_model or request_config["effective_model"],
            "thinking_requested": request_config["thinking_requested"],
            "thinking_applied": request_config["thinking_applied"],
            "thinking_budget": request_config["thinking_budget"],
            "thinking_effort": request_config["thinking_effort"],
            "fallback_used": bool(fallback_used),
            "fallback_reason": fallback_reason or "",
            "reasoning_content_present": bool(reasoning_content),
            "reasoning_content_length": len(reasoning_content),
            "structured_output_mode": request_config.get("structured_mode"),
        }

    def _get_structured_client(self, request_config):
        structured_mode = request_config.get("structured_mode", "json")
        mode = STRUCTURED_MODE_MAP.get(structured_mode, instructor.Mode.JSON)
        return instructor.from_litellm(self.completion_fn, mode=mode)

    def _do_structured_completion(self, messages, response_model, request_config, base_kwargs, json_schema_prompt=False):
        if json_schema_prompt:
            structured_messages = self._build_structured_json_messages(messages, response_model)
            create_kwargs = self._create_kwargs(structured_messages, request_config, base_kwargs)
            create_kwargs["response_format"] = {"type": "json_object"}
            try:
                response = self.completion_fn(**create_kwargs)
            except Exception as e:
                if not self._is_response_format_unsupported_error(str(e)):
                    raise
                create_kwargs.pop("response_format", None)
                response = self.completion_fn(**create_kwargs)
            usage = self._usage_to_dict(_read_attr_or_key(response, "usage"))
            try:
                result = self._parse_structured_response(response_model, response)
            except ValueError:
                # 不合格响应仍可能计费，重试前也要记下接口实际返回的用量。
                add_metrics(responses=1, unknown_usage=int(not usage), **usage)
                raise
            return result, usage, response, "json_schema_prompt"

        create_kwargs = self._create_kwargs(messages, request_config, base_kwargs)
        try:
            structured_client = self._get_structured_client(request_config)
        except Exception as exc:
            # 并发首次加载时 Instructor 的惰性注册表可能暂时缺项。此时还没发出请求，
            # 直接复用带相同 Pydantic 约束的 JSON 通道，不重复下载论文或等待网络重试。
            if type(exc).__name__ != "RegistryError" or "not registered" not in str(exc).lower():
                raise
            logger.info("结构化模式正在初始化，本请求使用 JSON 通道")
            return self._do_structured_completion(
                messages, response_model, request_config, base_kwargs, json_schema_prompt=True,
            )
        result, raw_response = structured_client.create_with_completion(
            response_model=response_model,
            max_retries=STRUCTURED_MAX_RETRIES,
            **create_kwargs,
        )
        usage = self._usage_to_dict(_read_attr_or_key(raw_response, "usage"))
        return result, usage, raw_response, None

    def _do_chat_completion(self, messages, thinking_mode=False, response_model=None, structured=False,
                            *, long_report=False, **kwargs):
        import random
        import time

        max_retries = 3
        backoff_factor = 2
        base_kwargs = dict(kwargs)
        json_schema_prompt = bool(base_kwargs.pop("json_schema_prompt", False))
        requested_config = self.get_analysis_request_config(thinking_mode=thinking_mode)
        has_images = any(isinstance(m.get("content"), list) and any(
            isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"]
        ) for m in messages)
        if has_images and self.provider == "deepseek" and requested_config["effective_model"].startswith("deepseek-v4-pro"):
            # Pro 不接受图片。原有 Flash 配置开启思考时仍可使用 Flash 图文思考。
            if not self.model.startswith(("deepseek-flash", "deepseek-v4-flash")):
                raise AIImageUnsupported("当前 DeepSeek 模型不支持图片")
            requested_config["effective_model"] = self.model
            logger.info("图表请求使用配置的 Flash，保留思考模式设置")

        if thinking_mode and not requested_config["thinking_applied"]:
            logger.warning("提供商 %s/%s 当前没有可用的思考模式能力，将使用普通模式", self.provider, self.model)

        request_sequence = [requested_config]
        if requested_config["thinking_applied"]:
            request_sequence.append(self.get_analysis_request_config(thinking_mode=False))

        fallback_reason = ""
        for index, request_config in enumerate(request_sequence):
            key = (self.provider, request_config["effective_model"])
            # 只给实际关闭思考的 DeepSeek 导读放宽输出。选页、分段、分类和翻译共用此客户端。
            if (long_report and self.provider == "deepseek"
                    and request_config["extra_body"].get("thinking", {}).get("type") == "disabled"):
                base_kwargs["max_tokens"] = ANALYSIS_MAX_TOKENS
                # 纯文本也复用图文 JSON 通道，在 Instructor 尝试重新解析和重发之前识别截断。
                json_schema_prompt = True
                logger.info("DeepSeek 非思考导读 model=%s max_tokens=%d", key[1], ANALYSIS_MAX_TOKENS)
            for attempt in range(max_retries):
                _wait_for_model(key)
                timeout = base_kwargs.get("timeout", AI_REQUEST_TIMEOUT)
                if time_remaining() < timeout:
                    raise AITransientError("剩余时间不足以安全地开始模型请求，留待补跑")
                try:
                    create_kwargs = self._create_kwargs(messages, request_config, base_kwargs)
                    if structured:
                        result, usage, raw_response, structured_mode_override = self._do_structured_completion(
                            messages,
                            response_model,
                            request_config,
                            base_kwargs,
                            json_schema_prompt=json_schema_prompt,
                        )
                        _check_finish(raw_response)
                        response_state = self._build_response_state(
                            request_config,
                            raw_response,
                            fallback_used=index > 0,
                            fallback_reason=fallback_reason,
                        )
                        if structured_mode_override:
                            response_state["structured_output_mode"] = structured_mode_override
                        add_metrics(responses=1, unknown_usage=int(not usage), **usage)
                        return result, usage, response_state

                    response = self.completion_fn(**create_kwargs)
                    content, usage = self._extract_content_and_usage(response)
                    add_metrics(responses=1, unknown_usage=int(not usage), **usage)
                    _check_finish(response)
                    if not content.strip():
                        raise ValueError("模型返回空白内容")
                    response_state = self._build_response_state(
                        request_config,
                        response,
                        fallback_used=index > 0,
                        fallback_reason=fallback_reason,
                    )
                    return content, usage, response_state
                except AIOutputTruncated:
                    if long_report:
                        logger.warning("导读输出被截断 model=%s max_tokens=%s，保留待办，不原样重试",
                                       key[1], base_kwargs.get("max_tokens", "服务端默认"))
                    raise
                except (AIConfigurationError, AITransientError, AIInputTooLarge, AIImageUnsupported):
                    raise
                except Exception as e:
                    permanent = permanent_ai_error(e)
                    if permanent:
                        raise permanent from e
                    error_msg = str(e).lower()
                    status = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
                    if status == 413 or any(k in error_msg for k in (
                        "context_length_exceeded", "maximum context length", "context window", "context length exceeded",
                        "too many images", "request too large", "payload too large", "request body too large", "input too long",
                    )):
                        raise AIInputTooLarge("模型上下文或请求体超限") from e
                    if has_images and any(k in error_msg for k in (
                        "does not support image", "images are not supported", "image input is not supported",
                        "image_url is not supported", "unsupported image input", "not a multimodal model",
                    )):
                        raise AIImageUnsupported("配置的模型不支持图片输入") from e
                    # 验证错误可能包含原文的 429、500 等数值，不能据此误判为 HTTP 状态。
                    is_rate_limit = (status == 429 or "rate limit" in error_msg or "too many requests" in error_msg
                                     or re.search(r"^(?:http\s+|error code:\s*)?429\b", error_msg))
                    transient = (is_rate_limit or status in {408, 500, 502, 503, 504}
                                 or isinstance(e, (TimeoutError, ConnectionError))
                                 or any(k in error_msg for k in ("timeout", "timed out", "connection error",
                                            "connection reset", "service unavailable", "bad gateway", "gateway timeout"))
                                 or re.search(r"^(?:http\s+|error code:\s*)?(?:500|502|503|504)\b", error_msg))
                    if transient:
                        delay = max(_retry_seconds(e), (5 if is_rate_limit else 0) + backoff_factor ** attempt + random.random())
                        if is_rate_limit:
                            with _RUNTIME_LOCK:
                                _COOLDOWNS[key] = max(_COOLDOWNS.get(key, 0), time.monotonic() + delay)
                        if attempt + 1 == max_retries or delay > min(300, time_remaining()):
                            raise AITransientError("模型限流" if is_rate_limit else "模型服务暂时不可用") from e
                        logger.warning("模型暂时不可用，尝试 %s/%s，等待 %.1f 秒", attempt + 1, max_retries, delay)
                        add_metrics(retries=1)
                        if not is_rate_limit:
                            time.sleep(delay)
                        continue
                    is_thinking_fallback = (
                        index == 0
                        and request_config["thinking_applied"]
                        and self._is_thinking_unsupported_error(str(e))
                    )

                    if structured and response_model is not None and not is_rate_limit and not is_thinking_fallback:
                        try:
                            recovered_result, recovered_usage, recovered_state = self._recover_structured_result_from_error_message(
                                response_model,
                                request_config,
                                str(e),
                                fallback_used=index > 0,
                                fallback_reason=fallback_reason,
                            )
                            logger.warning(
                                "结构化解析失败后，已从异常信息恢复 JSON 结果: provider=%s, model=%s, error=%s",
                                self.provider,
                                request_config["effective_model"],
                                type(e).__name__,
                            )
                            return recovered_result, recovered_usage, recovered_state
                        except Exception:
                            pass

                    if is_thinking_fallback:
                        fallback_reason = str(e)
                        logger.warning(
                            "提供商 %s/%s 不支持当前思考模式配置，将回退到普通模式: %s",
                            type(e).__name__,
                            request_config["effective_model"],
                            str(e),
                        )
                        break

                    if attempt < max_retries - 1:
                        wait_time = (backoff_factor ** attempt) + random.uniform(0, 1)
                        add_metrics(retries=1)
                        logger.warning(
                            "AI API调用失败 (尝试 %s/%s): %s。将在 %.1fs 后重试...",
                            attempt + 1,
                            max_retries,
                            type(e).__name__,
                            wait_time,
                        )
                        time.sleep(wait_time)
                    else:
                        raise ValueError(f"AI 输出在 {max_retries} 次尝试后仍然无效 ({self.provider})") from e


_ai_client_instance = None
_analysis_cleanup_instance = None


def get_ai_client():
    """获取或创建主 AI 客户端 (lazy init)"""
    global _ai_client_instance
    if _ai_client_instance is None:
        _ai_client_instance = AIClient(AI_PROVIDER, AI_MODEL)
    return _ai_client_instance


def get_analysis_cleanup_client():
    """获取或创建 analysis cleanup 客户端 (lazy init, 配置禁用时返回 None)"""
    global _analysis_cleanup_instance
    if _analysis_cleanup_instance is None and ANALYSIS_CLEANUP_ENABLED:
        try:
            _analysis_cleanup_instance = AIClient(ANALYSIS_CLEANUP_PROVIDER, ANALYSIS_CLEANUP_MODEL)
        except Exception as e:
            logger.warning("分析 cleanup 客户端初始化失败，将禁用 cleanup: %s", str(e))
    return _analysis_cleanup_instance


def get_analysis_cleanup_request_config():
    cleanup_client = get_analysis_cleanup_client()
    config = {
        "cleanup_requested": cleanup_client is not None,
        "cleanup_attempted": False,
        "cleanup_applied": False,
        "cleanup_provider": "",
        "cleanup_effective_model": "",
        "cleanup_thinking_requested": bool(ANALYSIS_CLEANUP_THINKING_MODE),
        "cleanup_thinking_applied": False,
        "cleanup_budget": None,
        "cleanup_effort": None,
        "cleanup_fallback_used": False,
        "cleanup_reasoning_content_present": False,
        "cleanup_structured_validated": False,
    }
    if not config["cleanup_requested"]:
        return config

    request_config = cleanup_client.get_analysis_request_config(thinking_mode=ANALYSIS_CLEANUP_THINKING_MODE)
    config.update(
        {
            "cleanup_provider": request_config["provider"],
            "cleanup_effective_model": request_config["effective_model"],
            "cleanup_thinking_requested": request_config["thinking_requested"],
            "cleanup_thinking_applied": request_config["thinking_applied"],
            "cleanup_budget": request_config["thinking_budget"],
            "cleanup_effort": request_config["thinking_effort"],
        }
    )
    return config
