"""Periscope >> DSL compiled to a LangGraph StateGraph.

``g(fn)`` registers a node named ``fn.__name__``. ``START >> g(a) >> g(b)``
links nodes. A conditional branch carries its own router:

    g(review) >> route(router, {"pass": END, "fail": g(act)})

A node after that branch is broadcast to every target that can continue
(``END`` is already finished, so it is skipped):

    a >> route(r, {"pass": A, "fail": B}) >> C    # A >> C and B >> C
"""

from __future__ import annotations

from typing import Any, Callable

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph


class PeriscopeError(Exception):
    """A graph that cannot be built."""


class DanglingChainError(PeriscopeError):
    """A ``>>`` chain stopped before it named a destination."""

    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in chains)
        super().__init__(
            "incomplete >> chain — a conditional map has no destination "
            "(write `a >> route(router, {\"yes\": b})`, not an empty map):\n"
            f"{listing}"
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


class Branch:
    """Router plus path map. Used as ``node >> route(router, {"pass": dest})``."""

    def __init__(self, router: Callable[..., Any], mapping: dict):
        if not callable(router):
            raise TypeError("route() expects a callable router")
        if not isinstance(mapping, dict):
            raise TypeError("route() expects a dict of label to destination")
        self.router = router
        self.mapping = mapping


def route(router: Callable[..., Any], mapping: dict) -> Branch:
    return Branch(router, mapping)


class _OpenMap:
    """``node >> route(router, {})`` — listed by compile() instead of being dropped."""

    def __init__(self, owner: graph, source: node):
        self.graph = owner
        self.source = source
        owner._pending.append(self)

    def describe(self) -> str:
        return f"{self.source.name} >> route({{}})"

    def __rshift__(self, other: object) -> Any:
        raise PeriscopeError(
            f"node {self.source.name!r} has an empty conditional map; "
            'write `node >> route(router, {"yes": dest})`'
        )


class Chain:
    """A ``>>`` expression. Later ``>>`` continues from the tip; the head is the entry.

    A chain used as a route value contributes its head as the destination. Edges
    already built along the chain stay in place.
    """

    def __init__(self, head: node, tip: Any):
        self.head = head
        self.tip = tip

    def __rshift__(self, other: object) -> Chain:
        stepped = self.tip >> other
        while isinstance(stepped, Chain):
            stepped = stepped.tip
        return Chain(self.head, stepped)


class Fan:
    """Branch targets of one conditional map. ``>> x`` broadcasts ``x`` to each."""

    def __init__(self, owner: graph, targets: list[Any]):
        self.graph = owner
        self.targets = targets

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, (dict, Branch)):
            raise PeriscopeError(
                "a conditional map cannot be followed by another map; "
                "branch again from a node"
            )
        dest = self.graph._resolve(other)
        continuable: list[node] = []
        seen: set[int] = set()
        for target in self.targets:
            if target is END or id(target) in seen:
                continue
            seen.add(id(target))
            continuable.append(target)
        if not continuable:
            raise PeriscopeError("every branch ends at END, so >> has nothing to continue")
        for target in continuable:
            self.graph._add(target, dest, None)
        return dest


class node:
    def __init__(self, g: graph, name: str, fn: Callable[..., Any]):
        self.graph = g
        self.name = name
        self.fn = fn

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, Branch):
            return Chain(self, self._branch(other))
        if isinstance(other, dict):
            raise PeriscopeError(
                "a conditional map needs a router: "
                'node >> route(router, {"pass": dest, "fail": other})'
            )
        if isinstance(other, str):
            raise TypeError(
                f"string {other!r} is not a destination. "
                'Use route(router, {"pass": dest}).'
            )
        target = self.graph._resolve(other)
        self.graph._add(self, target, None)
        return Chain(self, target)

    def _branch(self, branch: Branch) -> _OpenMap | Fan:
        if self in self.graph._routers:
            raise PeriscopeError(f"node {self.name!r} already has a conditional map")
        if not branch.mapping:
            return _OpenMap(self.graph, self)
        self.graph._routers[self] = branch.router
        targets: list[Any] = []
        for key, value in branch.mapping.items():
            if not isinstance(key, str) or key == "":
                raise PeriscopeError("conditional map keys must be non-empty strings")
            dest = self.graph._resolve(value)
            self.graph._add(self, dest, key)
            targets.append(dest)
        return Fan(self.graph, targets)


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
        self._seen: set[tuple[Any, ...]] = set()
        self._pending: list[_OpenMap] = []
        self._routers: dict[node, Callable[..., Any]] = {}

    def __call__(self, fn: Callable[..., Any], *, name: str | None = None) -> node:
        found = self._by_fn.get(fn)
        if found is not None:
            if name is not None and name != found.name:
                raise PeriscopeError(
                    f"node {found.name!r} is already registered and cannot be renamed to {name!r}"
                )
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
        created = node(self, node_name, fn)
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

    def _resolve(self, other: object) -> Any:
        """Turn a chain operand into END, an existing node, or a newly registered one."""
        if other is END:
            return END
        if isinstance(other, Chain):
            if other.head.graph is not self:
                raise PeriscopeError("Cannot link nodes that do not belong to the same graph")
            return other.head
        if isinstance(other, node):
            return other
        if isinstance(other, str):
            raise TypeError(
                f"string {other!r} is not a destination. "
                'Use route(router, {"pass": dest}).'
            )
        if callable(other):
            return self(other)
        raise TypeError(f"expected a node, END, or function, got {other!r}")

    def _add(self, source: Any, target: Any, label: str | None) -> None:
        for endpoint in (source, target):
            if isinstance(endpoint, node) and endpoint.graph is not self:
                raise PeriscopeError("Cannot link nodes that do not belong to the same graph")
        key = (id(source), id(target), label)
        if key in self._seen:
            return
        self._seen.add(key)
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
            router = self._routers.get(source)
            if router is None:
                labels = [text for _, text in edges]
                raise PeriscopeError(
                    f"node {source.name!r} has conditional edges {labels} but no router. "
                    'Write node >> route(router, {"pass": dest}).'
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
    "PeriscopeError",
    "graph",
    "node",
    "route",
]
