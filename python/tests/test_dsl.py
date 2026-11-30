"""Behavior tests for the Periscope LangGraph DSL."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import TypedDict

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph

from periscope import (
    END,
    START,
    DanglingChainError,
    GP_checkpointer,
    GP_entry,
    GP_finish,
    PeriscopeError,
    graph,
)


class Count(TypedDict):
    n: int


class Job(TypedDict):
    tries: int
    need: int
    log: list[str]


def inc(state: Count) -> dict:
    return {"n": state["n"] + 1}


def act(state: Job) -> dict:
    return {"tries": state["tries"] + 1, "log": state["log"] + ["act"]}


def review(state: Job) -> dict:
    return {"log": state["log"] + ["review"]}


def router(state: Job) -> str:
    return "pass" if state["tries"] >= state["need"] else "fail"


def plan(state: Job) -> dict:
    return {"log": state["log"] + ["plan"]}


def _review_loop() -> graph:
    g = graph(Job)
    START >> g(act) >> g(review, router) >> "pass" >> END
    g(review) >> "fail" >> g(act)
    return g


def test_linear_chain_runs_end_to_end():
    def a(state: Count) -> dict:
        return {"n": state["n"] + 1}

    def b(state: Count) -> dict:
        return {"n": state["n"] + 1}

    def c(state: Count) -> dict:
        return {"n": state["n"] + 1}

    g = graph(Count)
    START >> g(a) >> g(b) >> g(c) >> END
    app = g.compile()
    assert app.invoke({"n": 0}) == {"n": 3}
    assert [next(iter(chunk)) for chunk in app.stream({"n": 0}, stream_mode="updates")] == ["a", "b", "c"]


def test_conditional_label_routes_both_branches_and_loops():
    app = _review_loop().compile()
    once = app.invoke({"tries": 0, "need": 1, "log": []})
    assert (once["tries"], once["log"]) == (1, ["act", "review"])
    looped = app.invoke({"tries": 0, "need": 3, "log": []})
    assert looped["tries"] == 3
    assert looped["log"] == ["act", "review", "act", "review", "act", "review"]


def test_start_and_end_in_chains():
    g = graph(Count)
    only = g(inc, name="only")
    START >> only >> END
    app = g.compile()
    assert app.invoke({"n": 1}) == {"n": 2}
    edges = {(edge.source, edge.target) for edge in app.get_graph().edges}
    assert {(LG_START, "only"), ("only", LG_END)} <= edges
    with pytest.raises(PeriscopeError, match="END"):
        END >> only


def test_dangling_label_and_link_raise():
    g = graph(Count)

    def left(state: Count) -> dict:
        return state

    def right(state: Count) -> dict:
        return state

    g(left) >> "yes"
    g(right) >> "later"
    with pytest.raises(DanglingChainError) as caught:
        g.compile()
    message = str(caught.value)
    assert all(piece in message for piece in ("left", "yes", "right", "later"))


def test_duplicate_and_unknown_nodes():
    g = graph(Count)
    g(inc, name="a")
    with pytest.raises(PeriscopeError, match="duplicate node 'a'"):
        g(lambda state: state, name="a")
    with pytest.raises(PeriscopeError, match="missing"):
        g.access("missing")
    other = graph(Count)
    foreign = other(lambda state: state, name="foreign")
    with pytest.raises(PeriscopeError, match="same graph"):
        g.access("a") >> foreign


def test_unknown_route_raises():
    g = graph(Job)

    def step(state: Job) -> dict:
        return act(state)

    def bad(_state: Job) -> str:
        return "maybe"

    START >> g(step, bad) >> "pass" >> END
    g(step) >> "fail" >> g(step)
    with pytest.raises(KeyError, match="maybe"):
        g.compile().invoke({"tries": 0, "need": 1, "log": []})


def test_graph_level_props_applied():
    g = graph(Count)
    first = g(lambda state: {"n": state["n"] + 1}, name="a")
    second = g(lambda state: {"n": state["n"] + 1}, name="b")
    first >> second
    saver = MemorySaver()
    g >> GP_checkpointer(saver) >> GP_entry(first) >> GP_finish(second)
    app = g.compile(interrupt_before=["b"])
    assert app.checkpointer is saver
    config = {"configurable": {"thread_id": "counter"}}
    assert app.invoke({"n": 0}, config) == {"n": 1}
    assert app.get_state(config).next == ("b",)
    assert app.invoke(None, config) == {"n": 2}


def test_matches_handwritten_state_graph():
    g = graph(Job)
    START >> g(plan) >> g(act) >> g(review, router) >> "pass" >> END
    g(review) >> "fail" >> g(act)
    manual = StateGraph(Job)
    manual.add_node("plan", plan)
    manual.add_node("act", act)
    manual.add_node("review", review)
    manual.add_edge(LG_START, "plan")
    manual.add_edge("plan", "act")
    manual.add_edge("act", "review")
    manual.add_conditional_edges("review", router, {"pass": LG_END, "fail": "act"})
    initial = {"tries": 0, "need": 2, "log": []}
    assert g.compile().invoke(dict(initial)) == manual.compile().invoke(dict(initial))


def test_compiled_get_graph_edges_match_dsl():
    edges = {
        (edge.source, edge.target, edge.conditional, edge.data)
        for edge in _review_loop().compile().get_graph().edges
    }
    assert edges == {
        (LG_START, "act", False, None),
        ("act", "review", False, None),
        ("review", "act", True, "fail"),
        ("review", LG_END, True, "pass"),
    }


def test_multiline_create_chain_stays_one_statement():
    g = graph(Count)
    registered = g(inc)
    assert registered.name == "inc"
    assert g(inc) is registered


def test_duplicate_property_in_one_chain_raises():
    g = graph(Count)
    source = g(inc, name="src")
    sink = g(lambda state: state, name="dst")
    with pytest.raises(PeriscopeError, match="duplicate label"):
        source >> "yes" >> "no" >> sink


def test_conditional_without_router_raises():
    g = graph(Job)
    step = g(act, name="step")
    START >> step >> "pass" >> END
    step >> "fail" >> step
    with pytest.raises(PeriscopeError, match="router"):
        g.compile()


def test_unnamed_node_raises_on_compile():
    g = graph(Count)
    with pytest.raises(PeriscopeError, match="name"):
        g(inc, name="")


def test_example_plan_act_review():
    path = Path(__file__).resolve().parents[1] / "examples" / "plan_act_review.py"
    spec = importlib.util.spec_from_file_location("plan_act_review", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    final = module.run()
    assert final["attempts"] == 2
    assert final["notes"] == ["planned", "acted:1", "reviewed", "acted:2", "reviewed"]
