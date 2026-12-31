"""The request sent to Claude, and what a person is told when the service fails. No network is used."""
import json
from dataclasses import replace

import anthropic
import pytest

try:
    import httpx2 as httpx        # what the Anthropic SDK uses from 2.x on
except ImportError:
    import httpx

from firstread.agents.clients import LiveClient, ModelError, ReplayClient
from firstread.agents.loop import run_agent, strict_schema
from firstread.agents.reader import MapTable, Reading, reader_agent
from firstread.ingestion.documents import text_content


def client(settings, handler, model="claude-sonnet-5-6"):
    c = LiveClient(replace(settings, api_key="test-key", model=model))
    c._client = anthropic.Anthropic(api_key="test-key", base_url="https://api.anthropic.com", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return c


def message(content, stop="tool_use"):
    return httpx.Response(200, json={"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-6", "content": content, "stop_reason": stop, "stop_sequence": None,
                                     "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 700, "cache_creation_input_tokens": 30}})


def test_the_request_has_the_documented_shape(settings):
    seen = {}

    def handler(request):
        seen.update(url=str(request.url), body=json.loads(request.content), auth=request.headers.get("x-api-key") or request.headers.get("authorization"))
        return message([{"type": "text", "text": "ok"}], "end_turn")

    r = client(settings, handler).create(conversation="c", turn=0, system="s", tools=[{"name": "map_table", "description": "d", "input_schema": strict_schema(MapTable)}], messages=[{"role": "user", "content": "hi"}])
    b = seen["body"]
    assert seen["url"] == "https://api.anthropic.com/v1/messages" and seen["auth"] in ("test-key", "Bearer test-key")
    assert b["model"] == "claude-sonnet-5-6" and b["output_config"] == {"effort": "medium"} and b["cache_control"] == {"type": "ephemeral"} and b["tools"][0]["strict"] is True
    assert not {"tool_choice", "temperature", "top_p", "thinking"} & set(b), "current models reject a forced tool choice"
    assert r.input_tokens == 740 and r.output_tokens == 5                    # cached tokens are counted, so usage is not understated


def test_thinking_goes_back_unchanged_and_the_loop_finishes(settings):
    bodies = []
    thinking = {"type": "thinking", "thinking": "", "signature": "sig-abc"}

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return message([thinking, {"type": "tool_use", "id": "t1", "name": "record_facts", "input": {"facts": [{"field": "insured_name", "place": "p1", "quote": "Acme LLC", "value_text": "Acme LLC", "basis": "stated", "note": None}]}}])
        return message([{"type": "tool_use", "id": "t2", "name": "finish_document", "input": {"document_type": "covering_note", "rows_left_out": []}}])

    class Silent:
        def response(self, *_): pass
        def step(self, *_, **__): pass

    r = Reading("Covering email", text_content("Acme LLC would like cover."), True)
    run_agent(reader_agent(r, "k"), client(settings, handler), Silent())
    assert bodies[1]["messages"][1]["content"][0] == thinking and bodies[1]["messages"][2]["content"][0]["tool_use_id"] == "t1"
    assert r.document_type == "covering_note" and r.facts[0]["value"] == "Acme LLC"


@pytest.mark.parametrize("status, words", [(401, "did not accept the API key"), (429, "at its limit"), (529, "returned an error \\(529\\)"), (400, "returned an error \\(400\\)")])
def test_failures_are_explained(settings, status, words):
    c = client(settings, lambda _: httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": "details"}}))
    with pytest.raises(ModelError, match=words):
        c.create(conversation="c", turn=0, system="s", tools=[], messages=[{"role": "user", "content": "hi"}])


def test_no_connection_is_explained(settings):
    def handler(_):
        raise httpx.ConnectError("nope")
    with pytest.raises(ModelError, match="could not be reached"):
        client(settings, handler).create(conversation="c", turn=0, system="s", tools=[], messages=[{"role": "user", "content": "hi"}])


def test_a_stray_base_url_cannot_redirect_client_data(monkeypatch):
    from firstread.config import load_settings

    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://somewhere-else.example")
    monkeypatch.delenv("FIRSTREAD_BASE_URL", raising=False)
    assert str(LiveClient(replace(load_settings(), api_key="k"))._client.base_url).startswith("https://api.anthropic.com")


def test_without_a_key_there_is_no_live_client(settings):
    with pytest.raises(ModelError, match="No API key"):
        LiveClient(settings)


def test_a_recording_made_with_other_agents_says_so():
    c = ReplayClient({"model": "m", "conversations": {}})
    with pytest.raises(ModelError, match="different version of the agents"):
        c.create(conversation="reader:x", turn=0, system="", tools=[], messages=[])
