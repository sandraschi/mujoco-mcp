"""How the AI tools reach a language model.

FastMCP 4 has no ``ctx.sample``. The local Ollama model answers first, so the tools work with
every client. Only when Ollama is down is the client's own model borrowed: through the session
on a pre-2026-07-28 connection, by handing the question back as an input request on a current
one.
"""

from types import SimpleNamespace

import mcp.types as mcp_types
import pytest
from fastmcp import Client
from mcp.shared.exceptions import NoBackChannelError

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


def ctx_with(session, input_responses=None):
    return SimpleNamespace(session=session, input_responses=input_responses)


@pytest.fixture
def ollama(monkeypatch):
    calls = []

    def generate(prompt):
        calls.append(prompt)
        return "from ollama"

    monkeypatch.setattr(server, "_ollama_generate", generate)
    return calls


@pytest.fixture
def ollama_down(monkeypatch):
    calls = []

    def generate(prompt):
        calls.append(prompt)
        raise ConnectionError("ollama is not running")

    monkeypatch.setattr(server, "_ollama_generate", generate)
    return calls


async def test_ollama_answers_first_even_when_the_client_offers_a_model(ollama):
    session = FakeSession()
    text, from_client = await server._ask_llm(ctx_with(session), "plan a hop")
    assert (text, from_client) == ("from ollama", False)
    assert session.asked == []


async def test_no_context_uses_ollama(ollama):
    assert await server._ask_llm(None, "plan a hop") == ("from ollama", False)


async def test_with_ollama_down_an_older_client_is_asked_through_the_session(ollama_down):
    session = FakeSession()
    text, from_client = await server._ask_llm(ctx_with(session), "plan a hop")
    assert (text, from_client) == ("from the client", True)
    assert session.asked[0][0].content.text == "plan a hop"


async def test_with_ollama_down_a_current_client_is_handed_the_question(ollama_down):
    session = FakeSession(fail=NoBackChannelError("sampling/createMessage"))
    asked = await server._ask_llm(ctx_with(session), "plan a hop")
    assert isinstance(asked, mcp_types.InputRequiredResult)
    assert asked.input_requests["llm"].params.messages[0].content.text == "plan a hop"


async def test_the_answer_a_current_client_sends_back_is_used(ollama_down):
    answer = SimpleNamespace(content=SimpleNamespace(type="text", text="client answer"))
    ctx = ctx_with(FakeSession(), input_responses={"llm": answer})
    assert await server._ask_llm(ctx, "plan a hop") == ("client answer", True)
    assert ctx.session.asked == []
    assert ollama_down == []


async def test_a_client_without_a_model_is_not_asked(ollama_down):
    session = FakeSession(offers_sampling=False)
    with pytest.raises(server.LlmUnavailable) as err:
        await server._ask_llm(ctx_with(session), "plan a hop")
    assert session.asked == []
    assert "ollama is not running" in str(err.value)
    assert "does not offer sampling" in str(err.value)


async def test_no_model_anywhere_names_both_failures(ollama_down):
    session = FakeSession(fail=RuntimeError("client model broke"))
    with pytest.raises(server.LlmUnavailable) as err:
        await server._ask_llm(ctx_with(session), "plan a hop")
    assert "client model broke" in str(err.value)
    assert "ollama is not running" in str(err.value)


async def test_tools_report_where_the_answer_came_from(ollama):
    local = await server.agentic_sim_workflow(goal="hop", ctx=ctx_with(FakeSession()))
    assert local["plan_and_result"] == "from ollama"
    assert local["sampling_used"] is False


async def test_a_real_client_gets_ollama_when_it_runs(ollama):
    async def model(messages, params, context):
        return "the client's own model"

    async with Client(server.mcp, sampling_handler=model) as client:
        result = await client.call_tool("agentic_sim_workflow", {"goal": "hop"})
    assert result.data["plan_and_result"] == "from ollama"
    assert result.data["sampling_used"] is False


async def test_a_real_client_lends_its_model_when_ollama_is_down(ollama_down):
    async def model(messages, params, context):
        return "the client's own model"

    async with Client(server.mcp, sampling_handler=model) as client:
        result = await client.call_tool("agentic_sim_workflow", {"goal": "hop"})
    assert result.data["plan_and_result"] == "the client's own model"
    assert result.data["sampling_used"] is True


async def test_a_real_client_without_a_model_is_told_nothing_answered(ollama_down):
    async with Client(server.mcp) as client:
        result = await client.call_tool("agentic_sim_workflow", {"goal": "hop"})
    assert result.data["success"] is False
    assert "ollama is not running" in result.data["message"]
