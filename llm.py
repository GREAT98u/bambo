"""
llm.py — Ollama integration for the local coding agent.

Wraps the official `ollama` Python SDK to:
  - Send chat messages to Qwen2.5-Coder 14B
  - Stream responses token-by-token
  - Return full responses for programmatic parsing
"""

import ollama
from typing import Generator

# Model configuration
MODEL = "qwen2.5-coder:7b"
OLLAMA_HOST = "http://localhost:11434"

# Generation options — temperature=0 ensures deterministic JSON output
GENERATE_OPTIONS = {
    "temperature": 0,
    "top_p": 0.9,
    "num_predict": 4096,   # max output tokens — large enough for full HTML/CSS files
    "num_ctx": 16384,      # 16K context window (safe for 4GB VRAM with 7B model)
}


def _get_client() -> ollama.Client:
    """Return a configured Ollama client."""
    return ollama.Client(host=OLLAMA_HOST)


def chat(messages: list[dict]) -> str:
    """
    Send messages to the model and return the full response string.

    Args:
        messages: List of {"role": "system"/"user"/"assistant", "content": "..."}

    Returns:
        The model's response as a plain string.

    Raises:
        ConnectionError: If Ollama is not reachable.
        RuntimeError: If the model call fails.
    """
    try:
        client = _get_client()
        response = client.chat(
            model=MODEL,
            messages=messages,
            stream=False,
            options=GENERATE_OPTIONS,
        )
        return response["message"]["content"]
    except Exception as e:
        if "connection" in str(e).lower() or "refused" in str(e).lower():
            raise ConnectionError(
                f"Cannot connect to Ollama at {OLLAMA_HOST}. "
                "Make sure Ollama is running: `ollama serve`"
            ) from e
        raise RuntimeError(f"LLM call failed: {e}") from e


def stream_response(messages: list[dict]) -> Generator[str, None, None]:
    """
    Stream the model response token by token.

    Args:
        messages: List of {"role": "system"/"user"/"assistant", "content": "..."}

    Yields:
        String chunks as they arrive from the model.

    Raises:
        ConnectionError: If Ollama is not reachable.
        RuntimeError: If the model call fails.
    """
    try:
        client = _get_client()
        stream = client.chat(
            model=MODEL,
            messages=messages,
            stream=True,
            options=GENERATE_OPTIONS,
        )
        for chunk in stream:
            token = chunk["message"]["content"]
            if token:
                yield token
    except Exception as e:
        if "connection" in str(e).lower() or "refused" in str(e).lower():
            raise ConnectionError(
                f"Cannot connect to Ollama at {OLLAMA_HOST}. "
                "Make sure Ollama is running: `ollama serve`"
            ) from e
        raise RuntimeError(f"LLM streaming failed: {e}") from e


def check_connection() -> bool:
    """
    Check if Ollama is reachable and the model is available.

    Returns:
        True if everything is OK, False otherwise.
    """
    try:
        client = _get_client()
        models = client.list()
        available = [m["model"] for m in models.get("models", [])]
        return any(MODEL in m for m in available)
    except Exception:
        return False
