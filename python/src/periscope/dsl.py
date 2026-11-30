"""Periscope >> DSL compiled to a LangGraph StateGraph.

Register a node with ``g(function)`` — its name is ``function.__name__``.
``START >> g(a) >> g(b) >> END`` links those nodes. A string in the chain
is a conditional label (``review >> "pass" >> END``); the node's router,
passed as ``g(review, router)`` or ``review_node >> router``, returns it.
"""

from __future__ import annotations

from typing import Any, Callable

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph


class PeriscopeError(Exception):
    """A graph that cannot be built."""


class DanglingChainError(PeriscopeError):
    """A ``>>`` chain stopped on a label and never reached a destination."""

    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in chains)
        super().__init__(
            "incomplete >> chain — a label has no destination "
            f"(write `a >> \"yes\" >> b`, not `a >> \"yes\"`):\n{listing}"
        )


class _Setting:
    def __init__(self, kind: str, value: Any):
        self.kind = kind
        self.value = value


def _required(kind: str) -> Callable[[Any], _Setting]:
    def make(value: Any) -> _Setting:
        if value is None:
            raise TypeError(f"{kind} requires a value")
        return _Setting(kind, value)

    make.__name__ = kind
    return make


GP_checkpointer = _required("GP_checkpointer")
GP_entry = _required("GP_entry")
GP_finish = _required("GP_finish")


class LinkRef:
    """Returned only when a chain must keep going from a sentinel."""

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
        if not isinstance(other, node):
            raise TypeError("START only supports unconditional edges (`START >> node`)")
        other.graph._add(START, other, None)
        return other


START, END = _Sentinel("START"), _Sentinel("END")


def _lg(endpoint: Any) -> str:
    if endpoint is START:
        return LG_START
    if endpoint is END:
        return LG_END
    return endpoint.name


class PendingLink:
    """One conditional label waiting for the destination node."""

    def __init__(self, owner: graph, source: node, label: str):
        self.graph = owner
        self.source = source
        self.label = label
        owner._pending.append(self)

    def describe(self) -> str:
        return f"{self.source.name} >> {self.label!r}"

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, str):
            raise PeriscopeError("duplicate label in >> chain")
        if not isinstance(other, node) and other is not END:
            raise TypeError(f"expected a node or END after label {self.label!r}, got {other!r}")
        if self not in self.graph._pending:
            raise PeriscopeError(">> chain already completed")
        self.graph._add(self.source, other, self.label)
        self.graph._pending.remove(self)
        return other


class node:
    def __init__(self, g: graph, name: str, fn: Callable[..., Any], router: Callable[..., Any] | None):
        self.graph = g
        self.name = name
        self.fn = fn
        self.router = router

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, str):
            if other == "":
                raise PeriscopeError("a conditional label must be a non-empty string")
            return PendingLink(self.graph, self, other)
        if other is END or isinstance(other, node):
            self.graph._add(self, other, None)
            return other
        if callable(other):
            registered = self.graph._by_fn.get(other)
            if registered is not None:
                self.graph._add(self, registered, None)
                return registered
            self.router = other
            return self
        raise TypeError(
            f"{other!r} is not a node, END, label, or router. "
            "Link with `a >> b`, label with `a >> \"yes\" >> b`."
        )


class graph:
    """``g = graph(State)`` then ``g(fn)`` registers a node."""

    def __init__(self, state_schema: Any):
        if state_schema is None:
            raise TypeError("graph() requires a state schema, like graph(State)")
        self.state_schema = state_schema
        self.checkpointer: Any = None
        self._nodes: list[node] = []
        self._by_name: dict[str, node] = {}
        self._by_fn: dict[Callable[..., Any], node] = {}
        self._edges: list[tuple[Any, Any, str | None]] = []
        self._pending: list[PendingLink] = []

    def __call__(self, fn: Callable[..., Any], router: Callable[..., Any] | None = None, *, name: str | None = None) -> node:
        found = self._by_fn.get(fn)
        if found is not None:
            if name is not None and name != found.name:
                raise PeriscopeError(f"node {found.name!r} is already registered and cannot be renamed to {name!r}")
            if router is not None:
                found.router = router
            return found
        node_name = fn.__name__ if name is None else name
        if not isinstance(node_name, str) or node_name == "":
            raise PeriscopeError("node name must be a non-empty string")
        if node_name in (LG_START, LG_END):
            raise PeriscopeError(f"node name {node_name!r} is reserved by LangGraph")
        if node_name in self._by_name:
            raise PeriscopeError(
                f"duplicate node {node_name!r} — this graph already has a node with that name"
            )
        created = node(self, node_name, fn, router)
        self._nodes.append(created)
        self._by_name[node_name] = created
        self._by_fn[fn] = created
        return created

    def __rshift__(self, other: object) -> graph:
        if not isinstance(other, _Setting):
            raise TypeError("graph >> expects GP_checkpointer, GP_entry, or GP_finish.")
        if other.kind == "GP_checkpointer":
            self.checkpointer = other.value
        elif other.kind == "GP_entry":
            self._add(START, self._own(other.value), None)
        elif other.kind == "GP_finish":
            self._add(self._own(other.value), END, None)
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

    def _add(self, source: Any, target: Any, label: str | None) -> None:
        for endpoint in (source, target):
            if isinstance(endpoint, node) and endpoint.graph is not self:
                raise PeriscopeError("Cannot link nodes that do not belong to the same graph")
        self._edges.append((source, target, label))

    def compile(self, **kwargs: Any) -> Any:
        """Compiled LangGraph graph. ``interrupt_before`` and other keywords pass through."""
        if self._pending:
            raise DanglingChainError([pending.describe() for pending in self._pending])
        built = StateGraph(self.state_schema)
        for created in self._nodes:
            built.add_node(created.name, created.fn)
        conditional: dict[node, list[tuple[Any, str]]] = {}
        for source, target, label in self._edges:
            if label is None:
                built.add_edge(_lg(source), _lg(target))
            else:
                conditional.setdefault(source, []).append((target, label))
        for source, edges in conditional.items():
            if source.router is None:
                labels = [text for _, text in edges]
                raise PeriscopeError(
                    f"node {source.name!r} has conditional edges {labels} but no router. "
                    "Pass it as g(fn, router) or `node >> router`; "
                    "the router returns one of those labels."
                )
            built.add_conditional_edges(
                _lg(source),
                source.router,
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
    "PeriscopeError",
    "graph",
    "node",
]
