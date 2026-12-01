"""Periscope >> DSL compiled to a LangGraph StateGraph.

``g(fn)`` registers a node named ``fn.__name__``. ``>>`` links nodes.
``A >> [B, C]`` fans out in parallel; ``[B, C] >> D`` joins so D runs once.
``END`` after a list is one edge per leaf, not a join.

A function decorated with ``@router`` returns a node or ``END``.
``A >> pick >> [B, C]`` is a conditional edge. A node after that list is
reached from whichever branch ran (not a join). Lists of equal length pair
elementwise: ``[B, C] >> [r1, r2] >> [[D, E], [F, G]]``.
"""

from __future__ import annotations

from typing import Any, Callable

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph


class PeriscopeError(Exception):
    """A graph that cannot be built."""


class DanglingChainError(PeriscopeError):
    """A ``>>`` chain stopped on a router that never received its target list."""

    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in chains)
        super().__init__(
            "incomplete >> chain — a router has no target list "
            "(write `node >> router >> [A, B]`, not `node >> router`):\n"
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


class Router:
    """A function that returns a node or END. The next ``>>`` operand must be a list."""

    def __init__(self, fn: Callable[..., Any]):
        self.fn = fn
        self.__name__ = getattr(fn, "__name__", "router")

    def __call__(self, state: Any) -> Any:
        return self.fn(state)

    def __rrshift__(self, other: object) -> Any:
        if isinstance(other, list):
            return _seq_from_list(other) >> self
        return NotImplemented


def router(fn: Callable[..., Any]) -> Router:
    """Mark a function that returns a node or END. It must be followed by a list."""
    return Router(fn)


def _is_router(value: object) -> bool:
    return isinstance(value, Router)


class _Sentinel:
    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return self.name

    def __rshift__(self, other: object) -> Any:
        if self.name == "END":
            raise PeriscopeError("END cannot be the source of a >> chain")
        if not isinstance(other, node):
            raise TypeError("START only supports an edge to a node (`START >> node`)")
        other.graph._add(START, other, None)
        return other

    def __rrshift__(self, other: object) -> Any:
        if self.name == "END" and isinstance(other, list):
            return _seq_from_list(other) >> END
        return NotImplemented


START, END = _Sentinel("START"), _Sentinel("END")


def _lg(endpoint: Any) -> str:
    if endpoint is START:
        return LG_START
    if endpoint is END:
        return LG_END
    return endpoint.name


class Chain:
    """A simple node chain. List fan-out uses the head; a join uses the tail."""

    def __init__(self, head: node, tail: Any):
        self.head = head
        self.tail = tail

    def __rshift__(self, other: object) -> Any:
        nxt = self.tail >> other
        if isinstance(nxt, Chain):
            return Chain(self.head, nxt.tail)
        return nxt


class Seq:
    """A list of branch cursors. ``mode`` is ``par`` (fan-out) or ``cond`` (router)."""

    def __init__(self, graph: graph, items: list[Any], mode: str):
        self.graph = graph
        self.items = items
        self.mode = mode

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, list):
            if len(other) != len(self.items):
                raise PeriscopeError(
                    f"length mismatch: {len(self.items)} branches but {len(other)} items"
                )
            return Seq(self.graph, [_step(item, rhs) for item, rhs in zip(self.items, other)], "par")
        if other is END:
            for leaf in _node_leaves(self.items):
                self.graph._add(leaf, END, None)
            return END
        if _is_router(other):
            return Seq(self.graph, [_step(item, other) for item in self.items], "par")
        if isinstance(other, str):
            raise TypeError(
                f"string {other!r} is not a destination. "
                "Fan out with a list, or branch with `router >> [A, B]`."
            )
        dest = self.graph._as_node(other)
        par, cond = _classify(self.items, self.mode)
        if not par and not cond:
            raise PeriscopeError("every branch ends at END, so >> has nothing to continue")
        if par:
            self.graph._join(par, dest)
        for leaf in cond:
            self.graph._add(leaf, dest, None)
        return dest


class PendingRouter:
    def __init__(self, graph: graph, source: node, fn: Callable[..., Any]):
        self.graph = graph
        self.source = source
        self.fn = fn
        graph._pending.append(self)

    def describe(self) -> str:
        return f"{self.source.name} >> router"

    def __rshift__(self, other: object) -> Any:
        if _is_router(other):
            raise PeriscopeError("a router cannot follow a router; follow it with a list of nodes or END")
        if not isinstance(other, list):
            raise PeriscopeError("a router must be followed by a list of nodes or END")
        if not other:
            raise PeriscopeError("a router must be followed by a non-empty list")
        targets: list[Any] = []
        for item in other:
            if isinstance(item, (list, Chain, Seq, PendingRouter)) or _is_router(item):
                raise PeriscopeError("router targets must be a single node or END")
            if item is not END and not isinstance(item, node) and not callable(item):
                raise PeriscopeError("router targets must be a single node or END")
            targets.append(END if item is END else self.graph._as_node(item))
        self.graph._pending.remove(self)
        self.graph._conds.append((self.source, self.fn, targets))
        return Seq(self.graph, targets, "cond")


class node:
    def __init__(self, g: graph, name: str, fn: Callable[..., Any]):
        self.graph = g
        self.name = name
        self.fn = fn

    def __rshift__(self, other: object) -> Any:
        if isinstance(other, list):
            return _fanout(self, other)
        if isinstance(other, dict):
            raise PeriscopeError(
                "a bare dict is not a branch. "
                "Write `node >> router >> [A, B]`, with @router on the function."
            )
        if _is_router(other):
            return PendingRouter(self.graph, self, other)
        if isinstance(other, str):
            raise TypeError(
                f"string {other!r} is not a destination. "
                "Branch with `router >> [A, B]` or fan out with `[A, B]`."
            )
        target = self.graph._as_node(other)
        self.graph._add(self, target, None)
        return Chain(self, target)

    def __rrshift__(self, other: object) -> Any:
        if isinstance(other, list):
            return _seq_from_list(other) >> self
        return NotImplemented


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
        self._joins: list[tuple[list[node], node]] = []
        self._conds: list[tuple[node, Callable[..., Any], list[Any]]] = []
        self._pending: list[PendingRouter] = []

    def __call__(self, fn: Callable[..., Any], *, name: str | None = None) -> node:
        if _is_router(fn):
            raise PeriscopeError("a @router function is not a node; write `node >> router >> [A, B]`")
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

    def access(self, name: str) -> node:
        try:
            return self._by_name[name]
        except KeyError:
            raise PeriscopeError(f"unknown node {name!r}") from None

    def _own(self, item: object) -> node:
        if not isinstance(item, node) or item.graph is not self:
            raise PeriscopeError("GP_entry / GP_finish node must belong to this graph")
        return item

    def _as_node(self, other: object) -> Any:
        if other is END:
            return END
        if isinstance(other, node):
            return other
        if isinstance(other, str):
            raise TypeError(
                f"string {other!r} is not a destination. "
                "Branch with `router >> [A, B]` or fan out with `[A, B]`."
            )
        if _is_router(other):
            raise PeriscopeError("a router must be followed by a list of nodes or END")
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

    def _join(self, nodes: list[node], dest: node) -> None:
        uniq: list[node] = []
        seen: set[int] = set()
        for item in nodes:
            if id(item) in seen:
                continue
            seen.add(id(item))
            uniq.append(item)
        self._joins.append((uniq, dest))

    def compile(self, **kwargs: Any) -> Any:
        """Compiled LangGraph graph. ``interrupt_before`` and other keywords pass through."""
        if self._pending:
            raise DanglingChainError([pending.describe() for pending in self._pending])
        built = StateGraph(self.state_schema)
        for created in self._nodes:
            built.add_node(created.name, created.fn)
        for source, target, _label in self._edges:
            built.add_edge(_lg(source), _lg(target))
        for nodes, dest in self._joins:
            built.add_edge([item.name for item in nodes], dest.name)
        for source, fn, targets in self._conds:
            built.add_conditional_edges(_lg(source), _wrap(fn, targets), [_lg(item) for item in targets])
        checkpointer = kwargs.pop("checkpointer", self.checkpointer)
        return built.compile(checkpointer=checkpointer, **kwargs)


def _cursor(item: Any) -> Any:
    """Continuation point. A chain keeps its head for fan-out and continues at the tail."""
    if isinstance(item, Chain):
        return item.tail
    return item


def _step(cursor: Any, other: object) -> Any:
    if cursor is END:
        raise PeriscopeError("END cannot be the source of a >> chain")
    return cursor >> other


def _ends(owner: graph, value: object) -> tuple[Any, Any]:
    if value is END:
        return END, END
    if isinstance(value, node):
        return value, value
    if isinstance(value, Chain):
        if not isinstance(value.head, node) or (value.tail is not END and not isinstance(value.tail, node)):
            raise PeriscopeError("list items must be a node, END, or a simple chain of nodes")
        return value.head, value.tail
    if isinstance(value, (list, Seq, PendingRouter)) or _is_router(value):
        raise PeriscopeError("list items must be a node, END, or a simple chain of nodes")
    if callable(value):
        created = owner(value)
        return created, created
    raise PeriscopeError("list items must be a node, END, or a simple chain of nodes")


def _fanout(source: node, items: list) -> Seq:
    if not items:
        raise PeriscopeError("a fan-out list must not be empty")
    tails: list[Any] = []
    for item in items:
        head, tail = _ends(source.graph, item)
        source.graph._add(source, head, None)
        tails.append(tail)
    return Seq(source.graph, tails, "par")


def _find_graph(items: list) -> graph:
    for item in items:
        if isinstance(item, node):
            return item.graph
        if isinstance(item, Chain) and isinstance(item.head, node):
            return item.head.graph
        if isinstance(item, list):
            return _find_graph(item)
    raise PeriscopeError("a list on the left of >> needs at least one node")


def _cursor_from(owner: graph, value: object) -> Any:
    """Turn a list item into the cursor a later ``>>`` continues from.

    A nested list becomes a parallel group, so ``[[D, E], [F, G]] >> END``
    is one edge per leaf and ``>> X`` joins every leaf.
    """
    if isinstance(value, list):
        if not value:
            raise PeriscopeError("a fan-out list must not be empty")
        return Seq(owner, [_cursor_from(owner, item) for item in value], "par")
    return _ends(owner, value)[1]


def _seq_from_list(items: list) -> Seq:
    owner = _find_graph(items)
    return Seq(owner, [_cursor_from(owner, item) for item in items], "par")


def _node_leaves(items: list) -> list[node]:
    found: list[node] = []
    for item in items:
        item = _cursor(item)
        if isinstance(item, Seq):
            found.extend(_node_leaves(item.items))
        elif isinstance(item, node):
            found.append(item)
        elif isinstance(item, PendingRouter):
            raise PeriscopeError("a router must be followed by a list of nodes or END")
    return found


def _classify(items: list, mode: str) -> tuple[list[node], list[node]]:
    par: list[node] = []
    cond: list[node] = []
    for item in items:
        item = _cursor(item)
        if isinstance(item, Seq):
            child_par, child_cond = _classify(item.items, item.mode)
            par.extend(child_par)
            cond.extend(child_cond)
        elif isinstance(item, PendingRouter):
            raise PeriscopeError("a router must be followed by a list of nodes or END")
        elif isinstance(item, node):
            (par if mode == "par" else cond).append(item)
    return par, cond


def _wrap(fn: Callable[..., Any], targets: list[Any]) -> Callable[[Any], str]:
    allowed = {id(item): _lg(item) for item in targets}

    def wrapped(state: Any) -> str:
        choice = fn(state)
        name = allowed.get(id(choice))
        if name is None:
            label = getattr(choice, "name", repr(choice))
            raise PeriscopeError(f"router returned {label!r}, which is not in its target list")
        return name

    return wrapped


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
    "router",
]
