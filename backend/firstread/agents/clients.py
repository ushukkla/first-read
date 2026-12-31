"""Where model responses come from.

LiveClient    calls the Claude API (or any server that speaks the same Messages API).
ReplayClient  returns the responses saved from an earlier live run. The tools, evidence checks and gates
              around it still run for real, so a replay is a regression test as well as a stable demo.

There is no client for "rules" mode, because no model is involved. See rules_only.py.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..config import Settings


class ModelError(RuntimeError):
    """A model call failed. The message is written for the person who will see it."""


@dataclass(frozen=True)
class ModelResponse:
    content: list[dict]
    stop_reason: str
    input_tokens: int
    output_tokens: int
    ms: int


class ModelClient(Protocol):
    mode: str
    model: str

    def create(self, *, conversation: str, turn: int, system: str, tools: list[dict], messages: list[dict]) -> ModelResponse: ...


class LiveClient:
    mode = "live"

    def __init__(self, settings: Settings):
        import anthropic

        if not settings.api_key:
            raise ModelError("No API key is set, so live agents cannot run.")
        self._sdk = anthropic
        self.model = settings.model
        self._effort = settings.effort
        self._is_claude = settings.model.startswith("claude-")
        self._client = anthropic.Anthropic(api_key=settings.api_key, base_url=settings.base_url,
                                           timeout=settings.request_timeout_s, max_retries=2)

    def create(self, *, conversation: str, turn: int, system: str, tools: list[dict], messages: list[dict]) -> ModelResponse:
        params: dict = {"model": self.model, "max_tokens": 2000, "system": system, "tools": tools, "messages": messages}
        if self._is_claude:
            # Current Claude models refuse a forced tool_choice, so the loop checks for the finishing call instead.
            params |= {"max_tokens": 16000, "cache_control": {"type": "ephemeral"}, "output_config": {"effort": self._effort},
                       "tools": [{**t, "strict": True} for t in tools]}
        started = time.monotonic()
        a = self._sdk
        try:
            r = self._client.messages.create(**params)
        except a.AuthenticationError:
            raise ModelError("The model service did not accept the API key.") from None
        except a.RateLimitError:
            raise ModelError("The model service is at its limit. Try again in a few minutes.") from None
        except a.APITimeoutError:
            raise ModelError("The model service took too long to answer.") from None
        except a.APIConnectionError:
            raise ModelError("The model service could not be reached.") from None
        except a.APIStatusError as e:
            raise ModelError(f"The model service returned an error ({e.status_code}): {str(e.message)[:200]}") from None
        u = r.usage
        cached = (getattr(u, "cache_read_input_tokens", 0) or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0)
        return ModelResponse([b.model_dump(exclude_none=True) for b in r.content], r.stop_reason or "", u.input_tokens + cached,
                             u.output_tokens, int((time.monotonic() - started) * 1000))


class ReplayClient:
    mode = "replay"

    def __init__(self, recording: dict):
        self.recording = recording
        self.model = recording["model"]

    def create(self, *, conversation: str, turn: int, system: str, tools: list[dict], messages: list[dict]) -> ModelResponse:
        try:
            r = self.recording["conversations"][conversation][turn]
        except (KeyError, IndexError):
            raise ModelError("The recording has no answer for this step, so it was made with a different version of the agents.") from None
        return ModelResponse(r["content"], r["stop_reason"], r["input_tokens"], r["output_tokens"], r["ms"])


def recording_path(folder: Path, message_id: str) -> Path:
    slug = "".join(c if c.isalnum() or c == "-" else "_" for c in message_id.strip("<>").split("@")[0])
    return folder / f"{slug}.json"


def load_recording(folder: Path, message_id: str) -> dict | None:
    path = recording_path(folder, message_id)
    return json.loads(path.read_text()) if path.exists() else None
