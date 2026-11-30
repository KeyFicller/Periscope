"""Periscope >> DSL compiled to a LangGraph StateGraph.

`node(g) >> _name >> NP_action >> NP_router` builds a node. Linking it
(`review >> _name("pass") >> END`) is a conditional edge: once the node
already has a name and an action, `_name` / `label` select the route.
`NP_router(state)` returns that label. Shapes and Mermaid enums are C++ only.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph


class PeriscopeError(Exception):
    """A graph that cannot be built."""


class DanglingChainError(PeriscopeError):
    """A `>>` chain stopped on a label and never reached a destination."""

    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in chains)
        super().__init__(
            "incomplete >> chain — a label has no destination "
            f"(write `a >> _name(...) >> b`, not `a >> _name(...)`):\n{listing}"
        )


class Prop:
    """One `>>` value. `kind` is name, label, NP_action, NP_router, or a GP_* key."""

    def __init__(self, kind: str, value: Any):
        self.kind = kind
        self.value = value

    def __repr__(self) -> str:
        spelling = {"name": "_name", "label": "label"}.get(self.kind, self.kind)
        if self.kind in ("name", "label"):
            return f"{spelling}({self.value!r})"
        return spelling


def _text(value: object, spelling: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{spelling} expects a string")
    if value == "":
        raise PeriscopeError(f"{spelling} does not accept an empty string")
    return value


def _name(text: str) -> Prop:
    return Prop("name", _text(text, "_name()"))


def label(text: str) -> Prop:
    return Prop("label", _text(text, "label()"))


def _callable(kind: str):
    def make(fn: Any) -> Prop:
        if not callable(fn):
            raise TypeError(f"{kind} expects a callable")
        return Prop(kind, fn)

    make.__name__ = kind
    return make


NP_action = _callable("NP_action")
NP_router = _callable("NP_router")


def _setting(kind: str, *, required: bool = False):
    def make(value: Any) -> Prop:
        if required and value is None:
            raise TypeError(f"{kind} requires a value")
        return Prop(kind, value)

    make.__name__ = kind
    return make


GP_state = _setting("GP_state", required=True)
GP_checkpointer = _setting("GP_checkpointer", required=True)
GP_entry = _setting("GP_entry")
GP_finish = _setting("GP_finish")


class LinkRef:
    """The node a chain has reached, so the next `>>` starts there."""

    def __init__(self, target: Any):
        self.target = target

    def __rshift__(self, other: object) -> Any:
        return self.target >> other


class _Sentinel:
    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return self.name

    def __rshift__(self, other: object) -> Any:
        if self.name == "END":
            raise PeriscopeError("END cannot be the source of a >> chain")
        if isinstance(other, Prop):
            raise TypeError("START only supports unconditional edges (`START >> node`)")
        target = _destination(other)
        if not isinstance(target, node):
            raise PeriscopeError("START only supports unconditional edges (`START >> node`)")
        target.graph._add(START, target, None)
        return LinkRef(target)


START, END = _Sentinel("START"), _Sentinel("END")


def _destination(obj: object) -> Any:
    if obj is END or isinstance(obj, node):
        return obj
    if obj is START:
        raise PeriscopeError("START cannot be a >> destination")
    if isinstance(obj, LinkRef):
        return _destination(obj.target)
    if isinstance(obj, str):
        raise TypeError(
            f"bare string {obj!r} is not a node. "
            "Pass the node object, or use _name(...) / label(...) for a conditional label."
        )
    raise TypeError(f"expected a node, START, or END, got {obj!r}")


def _lg(endpoint: Any) -> str:
    if endpoint is START:
        return LG_START
    if endpoint is END:
        return LG_END
    return endpoint.name


class PendingLink:
    """One conditional label waiting for its destination node."""

    def __init__(self, owner: graph, source: node, label_prop: Prop):
        self.graph = owner
        self.source = source
        self.label = label_prop.value
        self.shown = repr(label_prop)
        owner._pending.append(self)

    def describe(self) -> str:
        return f"{self.source.name or '<unnamed>'} >> {self.shown}"

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, Prop) and other.kind in ("name", "label"):
            raise PeriscopeError(
                "duplicate OP_name in >> chain (not `_name` together with `label`)"
            )
        if self not in self.graph._pending:
            raise PeriscopeError(">> chain already completed")
        target = _destination(other)
        self.graph._add(self.source, target, self.label)
        self.graph._pending.remove(self)
        return LinkRef(target)


class node:
    """`node(g) >> _name(...) >> NP_action(...)`, optionally `>> NP_router(...)`."""

    def __init__(self, g: graph):
        if not isinstance(g, graph):
            raise TypeError("node() expects a periscope graph, like C++ node(graph)")
        self.graph = g
        self.name: str | None = None
        self._props: dict[str, Any] = {}
        self._linked = False
        g._nodes.append(self)

    def __rshift__(self, other: object) -> Any:
        # Properties apply until the node is linked. A second _name is a
        # duplicate while the node has no action yet; after NP_action it is
        # a conditional label (`review >> _name("pass") >> END`).
        if not self._linked and isinstance(other, Prop):
            if other.kind in ("NP_action", "NP_router"):
                self._put(other)
                return self
            if other.kind == "name" and self.name is None:
                self._put(other)
                return self
            if other.kind == "name" and "NP_action" not in self._props:
                raise PeriscopeError("duplicate OP_name in node(graph) >> chain")
        self._linked = True
        if isinstance(other, Prop) and other.kind in ("name", "label"):
            return PendingLink(self.graph, self, other)
        if isinstance(other, Prop):
            raise TypeError(f"{other!r} only applies while building the node, before it is linked.")
        target = _destination(other)
        self.graph._add(self, target, None)
        return LinkRef(target)

    def _put(self, prop: Prop) -> None:
        key = "OP_name" if prop.kind == "name" else prop.kind
        if key in self._props:
            raise PeriscopeError(f"duplicate {key} in node(graph) >> chain")
        if prop.kind == "name":
            if prop.value in self.graph._by_name:
                self.graph._nodes.remove(self)
                raise PeriscopeError(
                    f"duplicate node {prop.value!r} — this graph already has a node with that OP_name"
                )
            self.graph._by_name[prop.value] = self
            self.name = prop.value
        self._props[key] = prop.value


class graph:
    """`g >> GP_state / GP_checkpointer / GP_entry / GP_finish`."""

    def __init__(self) -> None:
        self.state_schema: Any = None
        self.checkpointer: Any = None
        self._nodes: list[node] = []
        self._by_name: dict[str, node] = {}
        self._edges: list[tuple[Any, Any, str | None]] = []
        self._pending: list[PendingLink] = []

    def __rshift__(self, other: object) -> graph:
        if not isinstance(other, Prop):
            raise TypeError(
                "graph >> expects GP_state, GP_checkpointer, GP_entry, or GP_finish."
            )
        if other.kind == "GP_state":
            self.state_schema = other.value
        elif other.kind == "GP_checkpointer":
            self.checkpointer = other.value
        elif other.kind == "GP_entry":
            self._add(START, self._own(other.value), None)
        elif other.kind == "GP_finish":
            self._add(self._own(other.value), END, None)
        else:
            raise TypeError(f"graph >> {other!r} is not a graph property.")
        return self

    def _own(self, item: object) -> node:
        if not isinstance(item, node) or item.graph is not self:
            raise PeriscopeError("GP_entry / GP_finish node must belong to this graph")
        return item

    def access(self, name: str) -> node:
        try:
            return self._by_name[name]
        except KeyError:
            raise PeriscopeError(f"unknown node {name!r}") from None

    def _add(self, source: Any, target: Any, label_text: str | None) -> None:
        for endpoint in (source, target):
            if isinstance(endpoint, node) and endpoint.graph is not self:
                raise PeriscopeError("Cannot link nodes that do not belong to the same graph")
        self._edges.append((source, target, label_text))

    def compile(self, **kwargs: Any) -> Any:
        """Compiled LangGraph graph. `interrupt_before` and other keywords pass through."""
        if self._pending:
            raise DanglingChainError([pending.describe() for pending in self._pending])
        unnamed = [created for created in self._nodes if not created.name]
        if unnamed:
            raise PeriscopeError(
                f"{len(unnamed)} incomplete node(graph) — name each node with >> _name(\"...\")"
            )
        if self.state_schema is None:
            raise PeriscopeError("graph has no GP_state. Configure it with `g >> GP_state(State)`.")
        built = StateGraph(self.state_schema)
        conditional: dict[node, list[tuple[Any, str]]] = {}
        for source, target, label_text in self._edges:
            if label_text is None:
                built.add_edge(_lg(source), _lg(target))
            else:
                conditional.setdefault(source, []).append((target, label_text))
        for created in self._nodes:
            action = created._props.get("NP_action")
            if action is None:
                raise PeriscopeError(
                    f"node {created.name!r} has no NP_action. Add >> NP_action(fn) in its create chain."
                )
            built.add_node(created.name, action)
        for source, edges in conditional.items():
            router = source._props.get("NP_router")
            labels = [text for _, text in edges]
            if router is None:
                raise PeriscopeError(
                    f"node {source.name!r} has conditional edges {labels} but no NP_router. "
                    "Add >> NP_router(fn); fn(state) must return one of those labels."
                )
            built.add_conditional_edges(
                _lg(source),
                router,
                {text: _lg(target) for target, text in edges},
            )
        checkpointer = kwargs.pop("checkpointer", self.checkpointer)
        return built.compile(checkpointer=checkpointer, **kwargs)


__all__ = [
    "END",
    "START",
    "DanglingChainError",
    "GP_checkpointer",
    "GP_entry",
    "GP_finish",
    "GP_state",
    "NP_action",
    "NP_router",
    "PeriscopeError",
    "_name",
    "graph",
    "label",
    "node",
]
