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
    DuplicateNodeError,
    DuplicatePropertyError,
    GP_checkpointer,
    GP_entry,
    GP_finish,
    GP_flowchart_direction,
    GP_state,
    GP_type,
    GraphMismatchError,
    LP_style,
    NP_action,
    NP_router,
    NP_shape,
    PeriscopeError,
    UnknownNodeError,
    UnknownRouteError,
    _class,
    _name,
    graph,
    label,
    node,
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
    g = graph()
    g >> GP_state(Job)
    act_n = node(g) >> _name("act") >> NP_action(act)
    review_n = (
        node(g)
        >> _name("review")
        >> NP_shape.k_diamond
        >> NP_action(review)
        >> NP_router(router)
    )
    START >> act_n >> review_n
    review_n >> _name("fail") >> LP_style.k_dashed >> LP_style.k_arrow_mask >> act_n
    review_n >> label("pass") >> END
    return g


def test_linear_chain_runs_end_to_end():
    g = graph()
    g >> GP_state(Count)
    first = node(g) >> _name("a") >> NP_shape.k_rectangle >> _class("Start") >> NP_action(inc)
    second = node(g) >> _name("b") >> NP_shape.k_rectangle >> NP_action(inc)
    third = node(g) >> _name("c") >> NP_shape.k_parallelogram >> NP_action(inc)
    START >> first >> second >> third >> END

    app = g.compile()
    assert app.invoke({"n": 0}) == {"n": 3}
    seen = [next(iter(chunk)) for chunk in app.stream({"n": 0}, stream_mode="updates")]
    assert seen == ["a", "b", "c"]


def test_conditional_label_routes_both_branches_and_loops():
    app = _review_loop().compile()

    once = app.invoke({"tries": 0, "need": 1, "log": []})
    assert once["tries"] == 1
    assert once["log"] == ["act", "review"]

    looped = app.invoke({"tries": 0, "need": 3, "log": []})
    assert looped["tries"] == 3
    assert looped["log"] == ["act", "review", "act", "review", "act", "review"]


def test_start_and_end_in_chains():
    g = graph()
    g >> GP_state(Count)
    only = node(g) >> _name("only") >> NP_action(inc)
    START >> only >> END

    app = g.compile()
    assert app.invoke({"n": 1}) == {"n": 2}
    edges = {(e.source, e.target) for e in app.get_graph().edges}
    assert (LG_START, "only") in edges
    assert ("only", LG_END) in edges

    with pytest.raises(PeriscopeError, match="END"):
        END >> only


def test_dangling_label_and_link_raise():
    g = graph()
    g >> GP_state(Count)
    left = node(g) >> _name("left") >> NP_action(inc)
    right = node(g) >> _name("right") >> NP_action(inc)
    left >> _name("yes")
    right >> LP_style.k_dashed

    with pytest.raises(Exception) as caught:
        g.compile()
    message = str(caught.value)
    assert type(caught.value).__name__ == "DanglingChainError"
    assert "left" in message
    assert "yes" in message
    assert "right" in message
    assert "LP_style" in message


def test_duplicate_and_unknown_nodes():
    g = graph()
    g >> GP_state(Count)
    node(g) >> _name("a") >> NP_action(inc)
    with pytest.raises(DuplicateNodeError, match="a"):
        node(g) >> _name("a") >> NP_action(inc)

    with pytest.raises(UnknownNodeError, match="missing"):
        g.access("missing")

    bare = node(g) >> _name("bare") >> NP_action(inc)
    with pytest.raises(TypeError, match="_name"):
        bare >> "no-such-node"

    other = graph()
    other >> GP_state(Count)
    foreign = node(other) >> _name("foreign") >> NP_action(inc)
    home = g.access("a")
    with pytest.raises(GraphMismatchError, match="same graph"):
        home >> foreign


def test_unknown_route_raises():
    g = graph()
    g >> GP_state(Job)

    def bad_router(_state: Job) -> str:
        return "maybe"

    step = node(g) >> _name("step") >> NP_action(act) >> NP_router(bad_router)
    START >> step
    step >> _name("pass") >> END
    step >> _name("fail") >> step

    app = g.compile()
    with pytest.raises(UnknownRouteError, match="maybe"):
        app.invoke({"tries": 0, "need": 1, "log": []})


def test_graph_level_props_applied():
    g = graph()
    first = node(g) >> _name("a") >> NP_action(inc)
    second = node(g) >> _name("b") >> NP_action(inc)
    first >> second
    saver = MemorySaver()
    g >> GP_state(Count) >> GP_checkpointer(saver) >> GP_entry(first) >> GP_finish(second)
    g >> _name("counter") >> GP_type.k_flowchart >> GP_flowchart_direction.k_left_to_right

    assert g.name == "counter"
    assert g.metadata["GP_type"] is GP_type.k_flowchart
    assert g.metadata["GP_flowchart_direction"] is GP_flowchart_direction.k_left_to_right

    app = g.compile(interrupt_before=["b"])
    assert app.checkpointer is saver
    config = {"configurable": {"thread_id": "counter"}}
    paused = app.invoke({"n": 0}, config)
    assert paused == {"n": 1}
    assert app.get_state(config).next == ("b",)
    assert app.invoke(None, config) == {"n": 2}


def test_matches_handwritten_state_graph():
    g = graph()
    g >> GP_state(Job)
    plan_n = node(g) >> _name("plan") >> NP_action(plan)
    act_n = node(g) >> _name("act") >> NP_action(act)
    review_n = node(g) >> _name("review") >> NP_action(review) >> NP_router(router)
    START >> plan_n >> act_n >> review_n
    review_n >> _name("pass") >> END
    review_n >> _name("fail") >> act_n
    dsl_app = g.compile()

    manual = StateGraph(Job)
    manual.add_node("plan", plan)
    manual.add_node("act", act)
    manual.add_node("review", review)
    manual.add_edge(LG_START, "plan")
    manual.add_edge("plan", "act")
    manual.add_edge("act", "review")
    manual.add_conditional_edges("review", router, {"pass": LG_END, "fail": "act"})
    manual_app = manual.compile()

    initial = {"tries": 0, "need": 2, "log": []}
    assert dsl_app.invoke(dict(initial)) == manual_app.invoke(dict(initial))


def test_compiled_get_graph_edges_match_dsl():
    app = _review_loop().compile()
    edges = {(edge.source, edge.target, edge.conditional, edge.data) for edge in app.get_graph().edges}
    assert edges == {
        (LG_START, "act", False, None),
        ("act", "review", False, None),
        ("review", "act", True, "fail"),
        ("review", LG_END, True, "pass"),
    }


def test_multiline_create_chain_stays_one_statement():
    g = graph()
    g >> GP_state(Count)
    created = (
        node(g)
        >> _name("a")
        >> NP_shape.k_diamond
        >> NP_action(inc)
    )
    START >> created >> END
    assert g.compile().invoke({"n": 4}) == {"n": 5}


def test_duplicate_property_in_one_chain_raises():
    g = graph()
    with pytest.raises(DuplicatePropertyError, match="OP_name"):
        node(g) >> _name("a") >> _name("b")

    g >> GP_state(Count)
    source = node(g) >> _name("src") >> NP_action(inc)
    sink = node(g) >> _name("dst") >> NP_action(inc)
    with pytest.raises(DuplicatePropertyError, match="OP_name"):
        source >> _name("yes") >> label("no") >> sink


def test_conditional_without_router_raises():
    g = graph()
    g >> GP_state(Job)
    step = node(g) >> _name("step") >> NP_action(act)
    START >> step
    step >> _name("pass") >> END
    step >> _name("fail") >> step
    with pytest.raises(PeriscopeError, match="NP_router"):
        g.compile()


def test_unnamed_node_raises_on_compile():
    g = graph()
    g >> GP_state(Count)
    node(g)
    with pytest.raises(PeriscopeError, match="_name"):
        g.compile()


def test_example_plan_act_review():
    path = Path(__file__).resolve().parents[1] / "examples" / "plan_act_review.py"
    spec = importlib.util.spec_from_file_location("plan_act_review", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    final = module.run()
    assert final["attempts"] == 2
    assert final["notes"] == ["planned", "acted:1", "reviewed", "acted:2", "reviewed"]
