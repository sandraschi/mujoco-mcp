"""How the AI tools reach a language model.

FastMCP 4 has no ``ctx.sample``. A client that still offers sampling is asked through the
session; every other client gets the local Ollama model.
"""

from types import SimpleNamespace

import pytest

from mujoco_mcp import server

pytestmark = pytest.mark.asyncio


class FakeSession:
    def __init__(self, offers_sampling=True, reply="from the client", fail=None):
        self.offers_sampling = offers_sampling
        self.reply = reply
        self.fail = fail
        self.asked = []

    def check_client_capability(self, capability):
        return self.offers_sampling

    async def create_message(self, messages, *, max_tokens, **kwargs):
        self.asked.append(messages)
        if self.fail:
            raise self.fail
        return SimpleNamespace(content=SimpleNamespace(type="text", text=self.reply))


def ctx_with(session):
    return SimpleNamespace(session=session)


@pytest.fixture
def ollama(monkeypatch):
    calls = []

    def generate(prompt):
        calls.append(prompt)
        return "from ollama"

    monkeypatch.setattr(server, "_ollama_generate", generate)
    return calls


async def test_a_client_that_offers_sampling_is_asked(ollama):
    session = FakeSession()
    text, sampled = await server._ask_llm(ctx_with(session), "plan a hop")
    assert (text, sampled) == ("from the client", True)
    assert session.asked[0][0].content.text == "plan a hop"
    assert ollama == []


async def test_a_client_without_sampling_gets_ollama(ollama):
    session = FakeSession(offers_sampling=False)
    text, sampled = await server._ask_llm(ctx_with(session), "plan a hop")
    assert (text, sampled) == ("from ollama", False)
    assert session.asked == []


async def test_failed_sampling_falls_back_to_ollama(ollama):
    session = FakeSession(fail=RuntimeError("no back-channel"))
    text, sampled = await server._ask_llm(ctx_with(session), "plan a hop")
    assert (text, sampled) == ("from ollama", False)


async def test_no_context_uses_ollama(ollama):
    assert await server._ask_llm(None, "plan a hop") == ("from ollama", False)


async def test_no_model_anywhere_names_both_failures(monkeypatch):
    def down(prompt):
        raise ConnectionError("ollama is not running")

    monkeypatch.setattr(server, "_ollama_generate", down)
    session = FakeSession(fail=RuntimeError("no back-channel"))
    with pytest.raises(server.LlmUnavailable) as err:
        await server._ask_llm(ctx_with(session), "plan a hop")
    assert "no back-channel" in str(err.value)
    assert "ollama is not running" in str(err.value)


async def test_tools_report_where_the_answer_came_from(ollama):
    sampled = await server.agentic_sim_workflow(goal="hop", ctx=ctx_with(FakeSession()))
    assert sampled["plan_and_result"] == "from the client"
    assert sampled["sampling_used"] is True
    local = await server.agentic_sim_workflow(goal="hop", ctx=None)
    assert local["plan_and_result"] == "from ollama"
    assert local["sampling_used"] is False
