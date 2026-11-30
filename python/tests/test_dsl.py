"""Behavior tests for the Periscope LangGraph DSL."""

from __future__ import annotations

import importlib.util
import operator
from pathlib import Path
from typing import Annotated, TypedDict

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
    route,
)


class Count(TypedDict):
    n: int


class Job(TypedDict):
    tries: int
    need: int
    log: list[str]


class Route(TypedDict):
    route: str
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
    START >> g(act) >> g(review) >> route(router, {"pass": END, "fail": g(act)})
    return g


def _route_graph() -> tuple[graph, dict]:
    """Small conditional graph. Returns the graph and the node functions."""

    def choose(state: Route) -> dict:
        return {}

    def pick(state: Route) -> str:
        return state["route"]

    def branch_a(state: Route) -> dict:
        return {"log": state["log"] + ["A"]}

    def branch_b(state: Route) -> dict:
        return {"log": state["log"] + ["B"]}

    def tail(state: Route) -> dict:
        return {"log": state["log"] + ["C"]}

    g = graph(Route)
    nodes = {"choose": choose, "pick": pick, "A": branch_a, "B": branch_b, "C": tail}
    return g, nodes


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

    g(left) >> route(lambda state: "yes", {})
    g(right) >> route(lambda state: "later", {})
    with pytest.raises(DanglingChainError) as caught:
        g.compile()
    message = str(caught.value)
    assert "left" in message and "right" in message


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

    START >> g(step) >> route(bad, {"pass": END, "fail": g(step)})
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
    START >> g(plan) >> g(act) >> g(review) >> route(router, {"pass": END, "fail": g(act)})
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
    g, nodes = _route_graph()
    source = g(nodes["choose"])
    with pytest.raises(PeriscopeError, match="another map"):
        source >> route(nodes["pick"], {"pass": g(nodes["A"])}) >> route(nodes["pick"], {"pass": g(nodes["C"])})


def test_conditional_without_router_raises():
    g = graph(Job)
    step = g(act, name="step")
    with pytest.raises(PeriscopeError, match="router"):
        START >> step >> {"pass": END, "fail": step}


def test_unnamed_node_raises_on_compile():
    g = graph(Count)
    with pytest.raises(PeriscopeError, match="name"):
        g(inc, name="")


def test_broadcast_continues_each_branch():
    g, nodes = _route_graph()
    START >> g(nodes["choose"]) >> route(nodes["pick"], {"pass": g(nodes["A"]), "fail": g(nodes["B"])}) >> g(nodes["C"]) >> END
    app = g.compile()
    assert app.invoke({"route": "pass", "log": []})["log"] == ["A", "C"]
    assert app.invoke({"route": "fail", "log": []})["log"] == ["B", "C"]


def test_broadcast_skips_end_and_rejects_all_end():
    g, nodes = _route_graph()
    START >> g(nodes["choose"]) >> route(nodes["pick"], {"pass": END, "fail": g(nodes["B"])}) >> g(nodes["C"]) >> END
    app = g.compile()
    assert app.invoke({"route": "pass", "log": []})["log"] == []
    assert app.invoke({"route": "fail", "log": []})["log"] == ["B", "C"]

    g2, nodes2 = _route_graph()
    with pytest.raises(PeriscopeError, match="END"):
        g2(nodes2["choose"]) >> route(nodes2["pick"], {"pass": END, "fail": END}) >> g2(nodes2["C"])


def test_broadcast_dedupes_shared_branch_node():
    g, nodes = _route_graph()
    START >> g(nodes["choose"]) >> route(nodes["pick"], {"pass": g(nodes["B"]), "fail": g(nodes["B"])}) >> g(nodes["C"]) >> END
    app = g.compile()
    assert app.invoke({"route": "pass", "log": []})["log"] == ["B", "C"]
    assert app.invoke({"route": "fail", "log": []})["log"] == ["B", "C"]
    edges = {(edge.source, edge.target, edge.conditional) for edge in app.get_graph().edges}
    assert sum(1 for src, dst, conditional in edges if src == "branch_b" and dst == "tail" and not conditional) == 1


def test_dict_value_function_is_registered_and_plain_call_is_a_node():
    g, nodes = _route_graph()

    def leaf(state: Route) -> dict:
        return {"log": state["log"] + ["leaf"]}

    choose = g(nodes["choose"])
    START >> choose >> route(nodes["pick"], {"pass": END, "fail": leaf}) >> END
    assert g.access("leaf").fn is leaf

    def downstream(state: Route) -> dict:
        return state

    start = g(nodes["A"])
    start >> downstream
    assert g.access("downstream").fn is downstream
    assert "downstream" not in g._routers


class Nest(TypedDict):
    a: str
    b: str
    c: str
    n: int
    log: list[str]


def _nest_fns() -> dict:
    def top(state: Nest) -> dict:
        return {"log": state["log"] + ["top"], "n": state["n"] + 1}

    def mid(state: Nest) -> dict:
        return {"log": state["log"] + ["mid"], "b": "q" if state["n"] > 1 else state["b"]}

    def low(state: Nest) -> dict:
        return {"log": state["log"] + ["low"]}

    def leaf(state: Nest) -> dict:
        return {"log": state["log"] + ["leaf"]}

    def side(state: Nest) -> dict:
        return {"log": state["log"] + ["side"]}

    def other(state: Nest) -> dict:
        return {"log": state["log"] + ["other"]}

    def sink(state: Nest) -> dict:
        return {"log": state["log"] + ["sink"]}

    def r1(state: Nest) -> str:
        return state["a"]

    def r2(state: Nest) -> str:
        return state["b"]

    def r3(state: Nest) -> str:
        return state["c"]

    return locals()


def test_nested_route_value_uses_chain_head():
    fns = _nest_fns()
    g = graph(Nest)
    START >> g(fns["top"]) >> route(fns["r1"], {
        "x": g(fns["mid"]) >> route(fns["r2"], {"p": g(fns["leaf"]), "q": g(fns["side"])}),
        "y": g(fns["other"]),
    })
    g(fns["leaf"]) >> END
    g(fns["side"]) >> END
    g(fns["other"]) >> END
    app = g.compile()
    assert app.invoke({"a": "y", "b": "p", "c": "m", "n": 0, "log": []})["log"] == ["top", "other"]
    assert app.invoke({"a": "x", "b": "p", "c": "m", "n": 0, "log": []})["log"] == ["top", "mid", "leaf"]
    assert app.invoke({"a": "x", "b": "q", "c": "m", "n": 0, "log": []})["log"] == ["top", "mid", "side"]
    edges = {(e.source, e.target, e.conditional, e.data) for e in app.get_graph().edges}
    assert ("top", "mid", True, "x") in edges
    assert ("top", "leaf", True, "x") not in edges
    assert ("mid", "leaf", True, "p") in edges
    assert ("mid", "side", True, "q") in edges


def test_broadcast_then_branch():
    fns = _nest_fns()
    g = graph(Nest)
    START >> g(fns["top"]) >> route(fns["r1"], {"p": g(fns["mid"]), "q": g(fns["side"])}) >> g(fns["low"]) >> route(
        fns["r2"], {"m": g(fns["leaf"]), "n": END}
    )
    g(fns["leaf"]) >> END
    app = g.compile()
    base = {"b": "m", "c": "m", "n": 0, "log": []}
    assert app.invoke({"a": "p", **base})["log"] == ["top", "mid", "low", "leaf"]
    assert app.invoke({"a": "q", **base})["log"] == ["top", "side", "low", "leaf"]
    assert app.invoke({"a": "p", "b": "n", "c": "m", "n": 0, "log": []})["log"] == ["top", "mid", "low"]


def test_nested_loop_back_to_outer_node():
    fns = _nest_fns()
    g = graph(Nest)
    START >> g(fns["top"]) >> route(fns["r1"], {
        "x": g(fns["mid"]) >> route(fns["r2"], {"p": g(fns["top"]), "q": g(fns["leaf"])}),
        "y": END,
    })
    g(fns["leaf"]) >> END
    app = g.compile()
    # n starts at 0. top bumps n to 1 and leaves b as "p", so mid routes back to top.
    # top then bumps n to 2 and mid rewrites b to "q", so the inner route exits to leaf.
    final = app.invoke({"a": "x", "b": "p", "c": "m", "n": 0, "log": []})
    assert final["log"] == ["top", "mid", "top", "mid", "leaf"]


def test_nested_end_and_broadcast():
    class Joined(TypedDict):
        a: str
        b: str
        log: Annotated[list[str], operator.add]

    def stamp(name: str):
        def step(_state) -> dict:
            return {"log": [name]}

        step.__name__ = name
        return step

    def r1(state) -> str:
        return state["a"]

    def r2(state) -> str:
        return state["b"]

    g = graph(Joined)
    top, mid, low, side, other = (g(stamp(name)) for name in ("top", "mid", "low", "side", "other"))
    START >> top >> route(r1, {
        "x": mid >> route(r2, {"p": END, "q": low}) >> side,
        "y": END,
    }) >> other >> END
    app = g.compile()
    assert app.invoke({"a": "y", "b": "p", "log": []})["log"] == ["top"]
    assert app.invoke({"a": "x", "b": "p", "log": []})["log"] == ["top", "mid", "other"]
    both = app.invoke({"a": "x", "b": "q", "log": []})["log"]
    assert both[:2] == ["top", "mid"]
    assert set(both) == {"top", "mid", "low", "side", "other"}
    assert both.index("low") < both.index("side")


def test_deep_nesting_three_levels():
    fns = _nest_fns()
    g = graph(Nest)
    START >> g(fns["top"]) >> route(fns["r1"], {
        "x": g(fns["mid"]) >> route(fns["r2"], {
            "p": g(fns["low"]) >> route(fns["r3"], {"m": g(fns["leaf"]), "n": END}),
            "q": g(fns["side"]),
        }),
        "y": g(fns["other"]),
    })
    g(fns["leaf"]) >> g(fns["sink"]) >> END
    g(fns["side"]) >> END
    g(fns["other"]) >> END
    app = g.compile()
    base = {"n": 0, "log": []}
    assert app.invoke({"a": "y", "b": "p", "c": "m", **base})["log"] == ["top", "other"]
    assert app.invoke({"a": "x", "b": "q", "c": "m", **base})["log"] == ["top", "mid", "side"]
    assert app.invoke({"a": "x", "b": "p", "c": "n", **base})["log"] == ["top", "mid", "low"]
    assert app.invoke({"a": "x", "b": "p", "c": "m", **base})["log"] == ["top", "mid", "low", "leaf", "sink"]
    edges = {(e.source, e.target, e.conditional, e.data) for e in app.get_graph().edges}
    assert edges == {
        (LG_START, "top", False, None),
        ("top", "mid", True, "x"),
        ("top", "other", True, "y"),
        ("mid", "low", True, "p"),
        ("mid", "side", True, "q"),
        ("low", "leaf", True, "m"),
        ("low", LG_END, True, "n"),
        ("leaf", "sink", False, None),
        ("sink", LG_END, False, None),
        ("side", LG_END, False, None),
        ("other", LG_END, False, None),
    }


def test_example_plan_act_review():
    path = Path(__file__).resolve().parents[1] / "examples" / "plan_act_review.py"
    spec = importlib.util.spec_from_file_location("plan_act_review", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    final = module.run()
    assert final["attempts"] == 2
    assert final["notes"] == ["planned", "acted:1", "reviewed", "acted:2", "reviewed"]
