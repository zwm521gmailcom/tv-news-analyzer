"""Qianwen Token Plan inference client (OpenAI-compatible endpoint).

Route verified live on 2026-11-26 against `deepseek-v4.1-flash-1017`:
  * minimal call            -> OK
  * 40-item evidence bundle -> 5,620 prompt tokens / 2.9s
  * narrative JSON          -> 26.6s / 2,787 completion tokens
  * schedule extraction     -> 18.2s / 3,138 tokens, 8/8 dates correct

Endpoint quirks, all measured — do not "simplify" these away:
  * `reasoning_effort: "off"` returns 400. Thinking is disabled with
    `enable_thinking: false` (or the literal effort `"none"`).
  * The `developer` role returns 400; only system/user/assistant are accepted.
  * `max_tokens` is shared between thinking and the final answer, so structured
    output needs a generous budget or the answer gets truncated.

The API key is read from `~/.dsh/.credentials.yaml` at call time and is never
logged, never returned, and never copied into the project's `.env`.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Optional

DEFAULT_BASE_URL = "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash-1017"
DEFAULT_MAX_TOKENS = 8192
DEFAULT_TIMEOUT_SECONDS = 300
CREDENTIALS_PATH = "~/.dsh/.credentials.yaml"
KEY_NAME = "DASHSCOPE_API_KEY"

_ALLOWED_ROLES = {"system", "user", "assistant"}


class QianwenError(RuntimeError):
    """Any failure talking to the inference endpoint (never contains the key)."""


def load_api_key(path: Optional[str] = None) -> str:
    """Read the API key from the DSH credentials file, or the environment.

    Kept out of the project's settings/.env on purpose: one source of truth,
    no copies of a live credential scattered across repos.
    """
    env = os.environ.get(KEY_NAME)
    if env:
        return env.strip()

    target = os.path.expanduser(path or CREDENTIALS_PATH)
    try:
        with open(target, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise QianwenError(f"cannot read credentials file: {type(exc).__name__}") from None

    match = re.search(rf"{KEY_NAME}:\s*(\S+)", text)
    if not match:
        raise QianwenError(f"{KEY_NAME} not found in credentials file")
    return match.group(1).strip().strip("'").strip('"')


def _normalise_messages(messages: list[dict]) -> list[dict]:
    out = []
    for msg in messages or []:
        role = str(msg.get("role") or "user")
        if role == "developer":
            role = "system"          # endpoint rejects developer outright
        if role not in _ALLOWED_ROLES:
            role = "user"
        out.append({"role": role, "content": str(msg.get("content") or "")})
    return out


def complete(messages: list[dict], *,
             model: Optional[str] = None,
             reasoning_effort: str = "high",
             max_tokens: int = DEFAULT_MAX_TOKENS,
             timeout: int = DEFAULT_TIMEOUT_SECONDS,
             base_url: Optional[str] = None,
             api_key: Optional[str] = None) -> dict:
    """One chat completion. Returns {content, raw, model, usage}.

    The raw response is always returned so a run can be replayed or audited
    even when the content turns out to be unusable.
    """
    key = api_key or load_api_key()
    url = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/chat/completions"

    effort = str(reasoning_effort or "high").strip().lower()
    thinking = True
    if effort in ("off", "none", "false"):
        # 'off' is rejected by the endpoint; disable thinking explicitly and
        # omit the effort field entirely rather than send an invalid value.
        thinking = False
        effort = None

    body: dict[str, Any] = {
        "model": model or DEFAULT_MODEL,
        "messages": _normalise_messages(messages),
        "max_tokens": int(max_tokens),
        "enable_thinking": thinking,
    }
    if effort:
        body["reasoning_effort"] = effort

    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise QianwenError(f"HTTP {exc.code}: {detail}") from None
    except (OSError, ValueError) as exc:
        raise QianwenError(f"transport failure: {type(exc).__name__}: {exc}") from None

    choices = payload.get("choices") or []
    if not choices:
        raise QianwenError("response contained no choices")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if content is None:
        raise QianwenError("response contained no message content")

    return {
        "content": content,
        "raw": payload,
        "model": payload.get("model"),
        "usage": payload.get("usage") or {},
    }


_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def extract_json(text: str) -> Any:
    """Parse a model reply as JSON, tolerating a markdown code fence.

    Raises QianwenError on anything unparseable — a half-understood reply must
    never be committed as a result.
    """
    cleaned = _FENCE_RE.sub("", str(text or "").strip()).strip()
    try:
        return json.loads(cleaned)
    except (TypeError, ValueError):
        pass
    # Last resort: the outermost object/array, in case of stray prose.
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if 0 <= start < end:
            try:
                return json.loads(cleaned[start:end + 1])
            except (TypeError, ValueError):
                continue
    raise QianwenError("model reply is not valid JSON")