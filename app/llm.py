"""The language models, with automatic fallback to the next one."""
import logging
import re
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage

from app import config

log = logging.getLogger(__name__)
_resting: dict[str, float] = {}  # model name -> when to try it again


class ModelsUnavailable(Exception):
    """Every model failed, or no key is set."""


@dataclass
class Model:
    name: str
    provider: str
    llm: Any


def load_models() -> list[Model]:
    models = []
    for entry in config.GENIE_MODELS:
        provider, _, name = entry.strip().partition(":")
        if provider == "google" and config.GEMINI_API_KEY:
            from langchain_google_genai import ChatGoogleGenerativeAI
            llm = ChatGoogleGenerativeAI(model=name, google_api_key=config.GEMINI_API_KEY, max_retries=1, timeout=25)
        elif provider == "anthropic" and config.ANTHROPIC_API_KEY:
            from langchain_anthropic import ChatAnthropic
            llm = ChatAnthropic(model=name, api_key=config.ANTHROPIC_API_KEY, max_tokens=4000, max_retries=1,
                                timeout=25)
        else:
            continue
        models.append(Model(name, provider, llm))
    return models


def _portable(messages: list[BaseMessage], model: Model) -> list[BaseMessage]:
    """Hidden reasoning data only makes sense to the model that wrote it. For others, keep text and tool calls."""
    return [AIMessage(content=m.text, tool_calls=m.tool_calls)
            if isinstance(m, AIMessage) and m.additional_kwargs.get("genie_model") != model.name else m
            for m in messages]


def _reason(error: Exception) -> str:
    """Error type, status code and which limit was hit. Never the full text: it can contain request details."""
    text = str(error)
    details = re.findall(r"\b[45]\d\d\b", text)[:1] + sorted(set(re.findall(r"Per(?:Day|Minute)", text)))
    return " ".join([type(error).__name__, *details])


async def ask(messages: list[BaseMessage], tools: list[dict], on_event: Callable[[dict], None]) -> AIMessage:
    """Stream one answer. If a model fails (rate limit, outage), try the next one."""
    # Models that failed a moment ago go last, but still get a chance: a slow answer is better than none.
    for model in sorted(load_models(), key=lambda m: _resting.get(m.name, 0) > time.monotonic()):
        whole: AIMessageChunk | None = None
        try:
            async for chunk in _stream(model, messages, tools):
                whole = chunk if whole is None else whole + chunk
                if chunk.text:
                    on_event({"type": "text", "text": chunk.text})
            if whole is None or not (whole.text.strip() or whole.tool_calls):
                raise ValueError("empty answer")
            usage = whole.usage_metadata or {}
            on_event({"type": "usage", "model": model.name, "input_tokens": usage.get("input_tokens", 0),
                      "output_tokens": usage.get("output_tokens", 0)})
            return AIMessage(content=whole.content, tool_calls=whole.tool_calls,
                             additional_kwargs={**whole.additional_kwargs, "genie_model": model.name})
        except Exception as error:
            reason = _reason(error)
            log.warning("%s failed (%s), trying the next model", model.name, reason)
            # Don't make every message wait for a model that just failed.
            _resting[model.name] = time.monotonic() + (900 if "PerDay" in reason else 60)
            log.debug("details", exc_info=error)
            on_event({"type": "restart", "model": model.name, "reason": reason})
    raise ModelsUnavailable


async def _stream(model: Model, messages: list[BaseMessage], tools: list[dict]) -> AsyncIterator[AIMessageChunk]:
    async for chunk in model.llm.bind_tools(tools).astream(_portable(messages, model)):
        yield chunk
