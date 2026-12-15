"""One place that builds every chat model, so all arms get the same controls (C1).

`init_chat_model` passes keyword arguments straight to the provider class, and the
names differ: ChatOllama has no `max_tokens`, `timeout` or `max_retries` fields and
silently ignores them. So the output cap, the timeout and the context window are
mapped per provider here:

    openai:            max_tokens, timeout, max_retries (one retry at most)
    deepseek:          the same, plus thinking mode switched off (see below)
    anthropic:         the same, plus thinking switched off (see below)
    ollama:            num_predict (= max_tokens), client timeout, num_ctx; no retry
                       (a local server; a failed call is recorded as it is)

DeepSeek (deepseek-flash in METHODOLOGY_NOTES): thinking mode is on by default, and in thinking
mode the API rejects a forced, named tool choice with a 400 error. LangChain's
structured output (`with_structured_output`, method "function_calling") forces exactly
that, so every risk-LLM call would fail. Thinking is switched off, which also matches
M1: gpt-5.2 runs with no reasoning tokens at its default.

Claude (M2, claude-sonnet-5-5): thinking is adaptive by default; the author chose to
switch it off (27 Nov) so all three arms run without reasoning. On Sonnet 5.5,
`{"type": "disabled"}` returns a 400; off is `{"type": "between_tools"}`. Sonnet 5.5 also
rejects a forced tool choice with a 400, so its structured output uses LangChain's
"json_schema" method (Anthropic structured outputs, `output_config.format`), which is
schema-enforced like M1's OpenAI default. `structured()` picks the method; every other
provider keeps its LangChain default, unchanged.

DeepSeek V4 Pro (M3, added 2 Dec after the first runs; METHODOLOGY_NOTES M3): its API
returns tool-call JSON with one extra closing brace at the end (27 Nov and 2 Dec trials,
seen in the raw reply), so LangChain can never parse it. For that model only,
`structured()` removes exactly one trailing "}" when that alone makes the JSON valid,
validates the result against the same schema, and marks the output `repaired`; any
other fault is left as a failure.

Temperature is never set: each model runs at its provider default (Q7), and the
evaluation records that.
"""

from __future__ import annotations

import json
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableLambda

from .config import LLM_MAX_RETRIES, OLLAMA_NUM_CTX

# Sent with every DeepSeek or Claude request (see the module docstring).
DEEPSEEK_EXTRA_BODY = {"thinking": {"type": "disabled"}}
ANTHROPIC_THINKING = {"type": "between_tools"}


def model_kwargs(provider: str, *, max_tokens: int, timeout: float, stream_usage: bool = False) -> dict[str, Any]:
    if provider == "ollama":
        return {"num_predict": max_tokens, "num_ctx": OLLAMA_NUM_CTX, "client_kwargs": {"timeout": timeout}}
    kwargs: dict[str, Any] = {"max_tokens": max_tokens, "timeout": timeout, "max_retries": LLM_MAX_RETRIES}
    if stream_usage:
        kwargs["stream_usage"] = True
    if provider == "deepseek":
        kwargs["extra_body"] = DEEPSEEK_EXTRA_BODY
    if provider == "anthropic":
        kwargs["thinking"] = ANTHROPIC_THINKING
    return kwargs


def structured_method(llm: Any) -> str | None:
    """The structured-output method to request, or None for LangChain's default."""
    return "json_schema" if type(llm).__name__ == "ChatAnthropic" else None


# Models whose API adds one closing brace to the tool-call JSON (M3; see the docstring).
TRAILING_BRACE_MODELS = frozenset({"deepseek-v4-pro"})
TRAILING_BRACE_REPAIR = "removed one extra closing brace at the end of the tool-call JSON (DeepSeek V4 Pro API fault, M3)"


def _model_name(llm: Any) -> str:
    return str(getattr(llm, "model_name", None) or getattr(llm, "model", None) or "")


def repair_trailing_brace(schema: type, out: dict[str, Any]) -> dict[str, Any]:
    """If parsing failed only because the tool-call JSON ends with one extra '}', parse it
    without that brace. Anything else, including a schema mismatch, stays a failure."""
    if out.get("parsed") is not None:
        return out
    raw = out.get("raw")
    for call in getattr(raw, "invalid_tool_calls", None) or []:
        args = call.get("args")
        if not isinstance(args, str):
            continue
        text = args.rstrip()
        if not text.endswith("}"):
            continue
        try:
            json.loads(text)
            continue  # valid as it is: not this fault
        except json.JSONDecodeError as e:
            if not e.msg.startswith("Extra data"):
                continue
        try:
            obj = json.loads(text[:-1])
            parsed = schema.model_validate(obj)
        except Exception:  # noqa: BLE001 - not repairable: leave the failure as it is
            continue
        return {**out, "parsed": parsed, "parsing_error": None, "repaired": TRAILING_BRACE_REPAIR}
    return out


def structured(llm: Any, schema: type) -> Any:
    """`llm.with_structured_output(schema, include_raw=True)`, with the method Claude needs
    and, for M3 only, the trailing-brace repair."""
    method = structured_method(llm)
    if method is None:
        chain = llm.with_structured_output(schema, include_raw=True)
    else:
        chain = llm.with_structured_output(schema, include_raw=True, method=method)
    if _model_name(llm) in TRAILING_BRACE_MODELS:
        chain = chain | RunnableLambda(lambda out: repair_trailing_brace(schema, out))
    return chain


def build_chat_model(model: str, provider: str, *, max_tokens: int, timeout: float, stream_usage: bool = False) -> BaseChatModel:
    return init_chat_model(
        model, model_provider=provider, **model_kwargs(provider, max_tokens=max_tokens, timeout=timeout, stream_usage=stream_usage)
    )
