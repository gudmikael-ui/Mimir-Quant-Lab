"""Categorize API failures without disclosing exception contents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


# ─── Categorization ─────────────────────────────────────────────────────────


@dataclass
class ErrorCategory:
    """One row in the categorisation table."""

    name: str                        # short slug, e.g. "encoding"
    title: str                       # user-facing one-liner
    suggested_action: str            # what to do next


def _categorize(exc: BaseException) -> ErrorCategory:
    """
    Inspect the exception (type + message) and return a category. Pure
    pattern-matching so this works even when the LLM provider is down.
    """
    name = type(exc).__name__
    msg = str(exc)
    msg_l = msg.lower()

    # Order matters: isinstance checks (most specific) before substring
    # matching. Otherwise an asyncio.TimeoutError gets caught by the
    # LLM-provider bucket because "timeout" appears in both lists.

    # Encoding — Windows charmap can't print Unicode arrows / +/- / etc.
    if isinstance(exc, UnicodeEncodeError):
        return ErrorCategory(
            name="encoding",
            title="The server console couldn't display a character in the response.",
            suggested_action=(
                "This is a Windows-specific issue with the cp1252 console "
                "encoding. The fix is in place for new responses; if it "
                "happens again, set the env var `PYTHONIOENCODING=utf-8` "
                "before starting the API server."
            ),
        )

    # Asyncio timeout (must come BEFORE the LLM-provider substring check
    # because that bucket also matches "timeout" / "timed out").
    import asyncio
    if isinstance(exc, asyncio.TimeoutError):
        return ErrorCategory(
            name="timeout",
            title="The skill took too long and timed out.",
            suggested_action=(
                "Try a shorter task (smaller date range, fewer assets) or "
                "re-run — the agents may have stalled on a single slow "
                "research call."
            ),
        )

    # Substring-based encoding catch (string messages from libraries that
    # raise plain Exception with a charmap message).
    if "codec can't encode" in msg_l or "charmap" in msg_l:
        return ErrorCategory(
            name="encoding",
            title="The server console couldn't display a character in the response.",
            suggested_action=(
                "Set `PYTHONIOENCODING=utf-8` before starting the API "
                "server. The internal print path is now Unicode-safe but "
                "some library prints aren't."
            ),
        )

    # LLM provider — anything that smells like an HTTP/network/auth/quota
    # error. Note: substring lists overlap with the timeout bucket above
    # (which is why isinstance(asyncio.TimeoutError) runs first).
    if any(s in msg_l for s in (
        "model provider", "openai", "anthropic", "groq", "ollama",
        "401", "403", "429", "rate limit", "quota",
        "api key", "apikey", "authentication", "unauthorized",
        "connection", "timed out", "timeout", "read timeout",
        "ssl", "certificate", "dns",
    )):
        return ErrorCategory(
            name="llm_provider",
            title="The LLM provider failed.",
            suggested_action=(
                "Check that your provider env vars are set (OPENAI_API_KEY / "
                "ANTHROPIC_API_KEY / OLLAMA_HOST etc.) and that the provider "
                "is reachable. If you're rate-limited, wait a minute and "
                "retry."
            ),
        )

    # Missing dataset / store key
    if isinstance(exc, KeyError) or "key" in msg_l and "not found" in msg_l:
        return ErrorCategory(
            name="missing_data",
            title="A required piece of data was missing.",
            suggested_action=(
                "Make sure a dataset is loaded on the chart before running "
                "this skill. If you just deleted or refreshed something, "
                "try fetching the data again."
            ),
        )

    # Type / attribute errors usually mean a bug — surface them with stack
    if isinstance(exc, (TypeError, AttributeError, ValueError)):
        return ErrorCategory(
            name="bug",
            title=f"Internal error: {name}.",
            suggested_action=(
                "Retry the request. If the error repeats, report the operation and the error category."
            ),
        )

    # File / IO
    if isinstance(exc, (FileNotFoundError, IsADirectoryError, PermissionError)):
        return ErrorCategory(
            name="filesystem",
            title=f"A filesystem error occurred ({name}).",
            suggested_action=(
                "Check the server's configuration and file permissions."
            ),
        )

    # Catch-all
    return ErrorCategory(
        name="unknown",
        title=f"Unexpected error: {name}.",
        suggested_action=(
            "Retry the request. If the error repeats, report the operation and the error category."
        ),
    )


@dataclass
class HandledError:
    reply: str
    data: Dict[str, Any]
    category: str


def handle_api_error(exc: BaseException) -> HandledError:
    try:
        category = _categorize(exc)
    except Exception:
        category = ErrorCategory("unknown", "Unexpected error.", "Retry the request.")
    # Exception bodies, request previews and tracebacks can contain secrets.
    print(f"[api_error_handler] category={category.name}", flush=True)
    return HandledError(
        reply=f"**{category.title}**\n\n_{category.suggested_action}_",
        data={"error": {"category": category.name, "message": category.title}},
        category=category.name,
    )
