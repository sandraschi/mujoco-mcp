"""The server as an MCP client sees it: tools, safety hints, prompts, resources, cards.

`_READ_ONLY = {"readonly": True}` was not a field of the MCP tool annotations, so no tool ever
carried a read-only hint although the docs said all of them did.
"""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mujoco")

from fastmcp import Client  # noqa: E402

from mujoco_mcp.server import mcp  # noqa: E402

READ_ONLY = {
    "sim_status",
    "get_state",
    "list_models",
    "list_props",
    "list_jobs",
    "export_frame",
    "analyze_sim_state",
    "analyze_sim_logs",
    "list_trajectories",
    "population_results",
    "training_status",
    "gpu_status",
}


def _run(coro):
    return asyncio.run(coro)


async def _tools():
    async with Client(mcp) as client:
        return {t.name: t for t in await client.list_tools()}


def _hint(tool, name: str):
    # by_alias gives the wire name on both MCP SDK 1.x and 2.x
    return (tool.annotations.model_dump(by_alias=True) if tool.annotations else {}).get(name)


def test_the_26_tools_and_3_cards_are_listed():
    tools = _run(_tools())
    cards = {n for n in tools if n.startswith("show_")}
    assert len(cards) == 3 and len(tools) - len(cards) == 26


def test_read_only_tools_say_so():
    tools = _run(_tools())
    assert {n for n, t in tools.items() if _hint(t, "readOnlyHint") is True} == READ_ONLY


def test_tools_that_change_things_are_marked_as_not_read_only():
    tools = _run(_tools())
    mutating = {n for n in tools if n not in READ_ONLY and not n.startswith("show_")}
    assert {n for n in mutating if _hint(tools[n], "readOnlyHint") is False} == mutating


def test_only_shutdown_and_free_gpu_are_marked_destructive():
    tools = _run(_tools())
    assert {n for n, t in tools.items() if _hint(t, "destructiveHint") is True} == {
        "shutdown_server",
        "free_gpu",
    }


def test_a_tool_call_returns_structured_data():
    async def call():
        async with Client(mcp) as client:
            return (await client.call_tool("training_status", {"job_id": "nope"})).data

    assert _run(call()) == {"success": False, "error": "No training job 'nope'"}


def test_prompts_skill_resource_and_cards_answer():
    async def probe():
        async with Client(mcp) as client:
            prompts = {p.name for p in await client.list_prompts()}
            skill = await client.read_resource("skill://mujoco-expert")
            card = await client.call_tool("show_sim_status_card", {})
            return prompts, skill[0].text, card.structured_content

    prompts, skill, card = _run(probe())
    assert prompts == {"debug_crashed_sim", "tune_control_policy", "compare_two_models"}
    assert "load_model" in skill
    assert card
