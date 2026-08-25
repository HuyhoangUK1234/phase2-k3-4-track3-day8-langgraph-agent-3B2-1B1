"""LLM factory helper.

Provides a simple interface to create LLM clients for use in nodes.
Students should use this helper so the lab works with any supported provider.

Usage in nodes:
    from .llm import get_llm
    llm = get_llm()
    response = llm.invoke("Hello")
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_ENV_LOADED = False


def load_env(dotenv_path: str | Path | None = None, override: bool = False) -> None:
    """Load key=value pairs from a .env file into os.environ.

    The project does not depend on python-dotenv, so this is a deliberately small parser:
    it skips blanks and ``#`` comments, strips one layer of quotes and, by default, never
    overwrites a variable that is already set in the real environment (CI wins over .env).
    Runs at most once per process unless an explicit path is given.
    """
    global _ENV_LOADED
    if _ENV_LOADED and dotenv_path is None:
        return

    if dotenv_path is None:
        # llm.py -> langgraph_agent_lab -> src -> project root
        candidate = Path(__file__).resolve().parents[2] / ".env"
        path = candidate if candidate.exists() else Path.cwd() / ".env"
    else:
        path = Path(dotenv_path)

    if dotenv_path is None:
        _ENV_LOADED = True
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        if override or key not in os.environ:
            os.environ[key] = value


def get_llm(model: str | None = None, temperature: float = 0.0) -> Any:  # noqa: ANN401
    """Create an LLM client from environment configuration.

    Checks for API keys in this order:
    1. GEMINI_API_KEY → ChatGoogleGenerativeAI
    2. OPENAI_API_KEY → ChatOpenAI
    3. ANTHROPIC_API_KEY → ChatAnthropic

    Override model with the `model` parameter or LLM_MODEL env var.
    """
    load_env()

    if os.getenv("GEMINI_API_KEY"):
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:
            raise RuntimeError("Install: pip install langchain-google-genai") from exc
        return ChatGoogleGenerativeAI(
            model=str(model or os.getenv("LLM_MODEL", "gemini-2.5-flash")),
            google_api_key=os.getenv("GEMINI_API_KEY"),
            temperature=temperature,
            # Node-level retry/backoff is handled in nodes._invoke_llm. Disabling the
            # provider's nested retries keeps one slow request from stalling a full run.
            retries=int(os.getenv("LLM_PROVIDER_RETRIES", "0")),
            request_timeout=float(os.getenv("LLM_REQUEST_TIMEOUT_SECONDS", "60")),
        )

    if os.getenv("OPENAI_API_KEY"):
        try:
            from langchain_openai import ChatOpenAI  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("Install: pip install langchain-openai") from exc
        return ChatOpenAI(
            model=str(model or os.getenv("LLM_MODEL", "gpt-4o-mini")),
            temperature=temperature,
        )

    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            from langchain_anthropic import ChatAnthropic  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("Install: pip install langchain-anthropic") from exc
        return ChatAnthropic(
            model=str(model or os.getenv("LLM_MODEL", "claude-sonnet-4-20250514")),
            temperature=temperature,
        )

    raise RuntimeError(
        "No LLM API key found. Set GEMINI_API_KEY, OPENAI_API_KEY, or ANTHROPIC_API_KEY in .env\n"
        "See .env.example for configuration."
    )


# Populate os.environ as early as possible so callers that only check os.getenv() -- pytest
# skip markers, for instance -- see the keys from .env too.
load_env()
