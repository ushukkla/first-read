"""The agent loop: ask the model, run the tools it calls, hand back the results, repeat until it finishes.

An agent can only do what its tools do. No tool in this product decides, sends, or writes to the policy
system. A tool that rejects its input explains why, and the agent gets to correct itself. Sending the same
refused call three times, running out of turns, a refusal, or a second cut-off answer ends the run as a failure
that a person sees.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from .clients import ModelClient, ModelError, ModelResponse


class Strict(BaseModel):
    """Base for tool inputs. Unknown keys are refused."""

    model_config = ConfigDict(extra="forbid")


class Rejected(Exception):
    """A tool refused its input. The message goes back to the agent."""


class AgentFailed(RuntimeError):
    """The agent did not finish. The message is written for a person."""


class ServiceFailed(AgentFailed):
    """The model service failed, not the agent. The next agent would only wait for the same thing."""


@dataclass
class Tool:
    name: str
    description: str
    input: type[BaseModel]
    run: Callable[[Any], str]
    finishes: bool = False

    def definition(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": strict_schema(self.input)}


@dataclass
class Agent:
    name: str
    conversation: str          # stable key, used to record and replay
    subject: str               # what a person would call this piece of work
    system: str
    first_message: str
    tools: list[Tool] = field(default_factory=list)
    max_turns: int = 12
    complete: Callable[[], bool] | None = None     # when code can tell the work is done, no finishing call is needed


class Recorder(Protocol):
    def response(self, agent: Agent, turn: int, r: ModelResponse) -> None: ...
    def step(self, agent: str, subject: str, kind: str, name: str, input_: Any, output: str, ok: bool, ms: int,
             tokens: tuple[int, int] | None = None) -> None: ...


def strict_schema(model: type[BaseModel]) -> dict:
    """Pydantic's JSON Schema with references inlined, every property required and no extras allowed."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk({**defs[node["$ref"].split("/")[-1]], **{k: v for k, v in node.items() if k != "$ref"}})
        out: dict = {}
        for key, value in node.items():
            if key == "properties":
                out[key] = {name: walk(prop) for name, prop in value.items()}
            elif key not in ("title", "default"):
                out[key] = walk(value)
        if out.get("type") == "object":
            out["additionalProperties"] = False
            out["required"] = list(out.get("properties", {}))
        return out

    return walk(schema)


_STOPPED = {
    "refusal": "The model declined to continue.",
    "max_tokens": "The model's answer was cut off.",
    "model_context_window_exceeded": "The file is too long for the model.",
    "schema_enforcement_failed": "The model's answer did not fit the required form.",
}


def run_agent(agent: Agent, client: ModelClient, recorder: Recorder) -> None:
    tools = {t.name: t for t in agent.tools}
    definitions = [t.definition() for t in agent.tools]
    finish = next((t.name for t in agent.tools if t.finishes), None)
    messages: list[dict] = [{"role": "user", "content": agent.first_message}]
    reminders, refused, cut_off = 0, {}, False       # `refused` counts how often each exact call has been refused
    for turn in range(agent.max_turns):
        try:
            r = client.create(conversation=agent.conversation, turn=turn, system=agent.system, tools=definitions, messages=messages)
        except ModelError as e:
            recorder.step(agent.name, agent.subject, "model", client.model, None, str(e), False, 0)
            raise ServiceFailed(str(e)) from None
        recorder.response(agent, turn, r)
        calls = [b for b in r.content if b.get("type") == "tool_use"]
        said = " ".join(b["text"].strip() for b in r.content if b.get("type") == "text" and b.get("text"))
        recorder.step(agent.name, agent.subject, "model", client.model, None,
                      said[:600] or f"Called {len(calls)} tool{'s' if len(calls) != 1 else ''}", r.stop_reason not in _STOPPED, r.ms, (r.input_tokens, r.output_tokens))
        if r.stop_reason == "max_tokens" and not cut_off:
            cut_off = True                               # half an answer cannot be kept, so ask once more for a shorter one
            _add_text(messages[-1], "Your answer was too long and was cut off, so nothing in it was used. Answer again, and keep it much shorter.")
            continue
        if r.stop_reason in _STOPPED:
            raise AgentFailed(_STOPPED[r.stop_reason])
        messages.append({"role": "assistant", "content": r.content})   # unchanged, including any thinking blocks
        if not calls:
            reminders += 1
            if reminders > 2:
                raise AgentFailed("The agent stopped before finishing.")
            messages.append({"role": "user", "content": "The work is not finished. Use the tools" + (f", and call {finish} when you are done." if finish else ".")})
            continue
        results, all_ok, done = {}, True, False
        for call in sorted(calls, key=lambda c: c["name"] == finish):      # the finishing call goes last
            if call["name"] == finish and not all_ok:
                text, ok = f"Not finished yet: something above was rejected. Fix it or leave it out, then call {finish} again.", False
            else:
                text, ok = _run_tool(tools, call, agent, recorder)
            all_ok &= ok
            if not ok:
                key = (call["name"], json.dumps(call["input"], sort_keys=True, default=str))
                refused[key] = refused.get(key, 0) + 1
                if refused[key] == 3 and call["name"] != finish:
                    raise AgentFailed("The agent kept sending an answer that the checks refuse.")
            done |= ok and call["name"] == finish
            results[call["id"]] = {"type": "tool_result", "tool_use_id": call["id"], "content": text, "is_error": not ok}
        if done or (agent.complete and agent.complete()):
            return
        messages.append({"role": "user", "content": [results[c["id"]] for c in calls]})
    raise AgentFailed(f"The agent did not finish within {agent.max_turns} turns.")


def _add_text(message: dict, text: str) -> None:
    content = message["content"]
    message["content"] = [*([{"type": "text", "text": content}] if isinstance(content, str) else content), {"type": "text", "text": text}]


def _run_tool(tools: dict[str, Tool], call: dict, agent: Agent, recorder: Recorder) -> tuple[str, bool]:
    started = time.monotonic()
    tool, ok = tools.get(call["name"]), True
    try:
        if tool is None:
            raise Rejected(f"There is no tool called '{call['name']}'.")
        text = tool.run(tool.input.model_validate(call["input"]))
    except ValidationError as e:
        ok, text = False, "The input does not fit the tool: " + "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()[:5])
    except Rejected as e:
        ok, text = False, str(e)
    recorder.step(agent.name, agent.subject, "tool", call["name"], call["input"], text, ok, int((time.monotonic() - started) * 1000))
    return text, ok


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=None, separators=(",", ":"), default=str)
