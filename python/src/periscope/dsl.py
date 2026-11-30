"""Periscope `>>` DSL that compiles to a LangGraph StateGraph.

Create a node in one statement::

    plan = node(g) >> _name("plan") >> NP_action(plan_fn)

A later statement links nodes. A `_name` / `label` sitting before the
destination is a conditional edge, selected by that node's `NP_router`::

    review >> _name("pass") >> END
    review >> _name("fail") >> act

`graph.compile()` rejects dangling chains, then returns LangGraph's compiled
graph so checkpointing, interrupt, and streaming stay on the real runtime.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph

from periscope.errors import (
    DanglingChainError,
    DuplicateNodeError,
    DuplicatePropertyError,
    GraphMismatchError,
    PeriscopeError,
    UnknownNodeError,
    UnknownRouteError,
)
from periscope.properties import (
    ClassLiteral,
    GP_checkpointer,
    GP_entry,
    GP_finish,
    GP_state,
    NP_action,
    NP_router,
    NameLiteral,
    PropEnum,
    label,
)
from periscope.statement import user_statement_key

_MISMATCH = "Cannot link nodes that do not belong to the same graph"
_NODE_CREATE = (
    "A node(graph) >> chain accepts _name, _class, NP_shape, NP_action, and NP_router. "
    "Link nodes in a later statement (`a >> b`)."
)


def _is_node_property(obj: object) -> bool:
    if isinstance(obj, (NameLiteral, ClassLiteral, NP_action, NP_router)):
        return True
    return isinstance(obj, PropEnum) and obj.key.startswith("NP_")


def _is_link_decoration(obj: object) -> bool:
    if isinstance(obj, (NameLiteral, label)):
        return True
    return isinstance(obj, PropEnum) and obj.key.startswith("LP_")


def _property_key(obj: object) -> str:
    if isinstance(obj, PropEnum):
        return obj.key
    key = getattr(obj, "key", None)
    if isinstance(key, str):
        return key
    raise TypeError(f"{obj!r} is not a Periscope property")


class Edge:
    def __init__(self, source: Any, target: Any, label_text: str | None, style: int | None):
        self.source = source
        self.target = target
        self.label = label_text
        self.style = style


class LinkRef:
    """Result of `a >> b`: further `>>` continues from the destination, as in C++ `link_ref`."""

    def __init__(self, target: Any):
        self.target = target

    def __rshift__(self, other: object) -> Any:
        return self.target >> other

    def __repr__(self) -> str:
        return f"link({self.target!r})"


class _Start:
    def __rshift__(self, other: object) -> LinkRef:
        if _is_link_decoration(other) or _is_node_property(other):
            raise TypeError("START only supports unconditional edges (`START >> node`)")
        target = _as_target(other)
        if not isinstance(target, node):
            raise PeriscopeError("START only supports unconditional edges (`START >> node`)")
        target.graph._add_edge(START, target, [])
        return LinkRef(target)

    def __repr__(self) -> str:
        return "START"


class _End:
    def __rshift__(self, other: object) -> Any:
        raise PeriscopeError("END cannot be the source of a >> chain")

    def __repr__(self) -> str:
        return "END"


START = _Start()
END = _End()


def _as_target(obj: object) -> Any:
    if obj is END:
        return END
    if obj is START:
        raise PeriscopeError("START cannot be a >> destination")
    if isinstance(obj, LinkRef):
        return _as_target(obj.target)
    if isinstance(obj, node):
        return obj
    if isinstance(obj, str):
        raise TypeError(
            f"bare string {obj!r} is not a node. "
            "Pass the node object, or use _name(...) / label(...) for a conditional label."
        )
    raise TypeError(
        f"expected a node, START, or END, got {obj!r}. "
        "Conditional labels use _name(...) or label(...), not a bare value."
    )


def _endpoint_id(endpoint: Any) -> tuple[Any, ...]:
    if endpoint is START:
        return ("start",)
    if endpoint is END:
        return ("end",)
    return ("node", id(endpoint))


def _endpoint_name(endpoint: Any) -> str:
    if endpoint is START:
        return LG_START
    if endpoint is END:
        return LG_END
    if isinstance(endpoint, node) and endpoint.name:
        return endpoint.name
    raise PeriscopeError(f"edge endpoint {endpoint!r} has no OP_name")


def _disp(endpoint: Any) -> str:
    if endpoint is START:
        return "START"
    if endpoint is END:
        return "END"
    if isinstance(endpoint, node):
        return endpoint.name or "<unnamed>"
    return repr(endpoint)


def _fold_decorations(decorations: list[object]) -> tuple[str | None, int | None]:
    text: str | None = None
    style: int | None = None
    for deco in decorations:
        if isinstance(deco, (NameLiteral, label)):
            if text is not None:
                raise DuplicatePropertyError(
                    "duplicate replace-strategy property OP_name in >> chain "
                    '(e.g. not `_name("Yes")` together with `label(...)`)'
                )
            text = deco.value
        elif isinstance(deco, PropEnum) and deco.key == "LP_style":
            style = deco.value if style is None else style | deco.value
        else:
            raise TypeError(
                f"{deco!r} cannot decorate a link. Between nodes, use _name(...), label(...), or LP_style."
            )
    return text, style


class PendingLink:
    """Incomplete `>>` chain. C++ aborts in the destructor; Python reports it from compile()."""

    def __init__(self, owner: graph, source: node, first: object):
        self.graph = owner
        self.source = source
        self.decorations: list[object] = []
        self.done = False
        self._push(first)
        owner._pending.append(self)

    def _push(self, deco: object) -> None:
        if isinstance(deco, (NameLiteral, label)):
            if any(isinstance(item, (NameLiteral, label)) for item in self.decorations):
                raise DuplicatePropertyError(
                    "duplicate replace-strategy property OP_name in >> chain "
                    '(e.g. not `_name("Yes")` together with `label(...)`)'
                )
        elif not (isinstance(deco, PropEnum) and deco.key == "LP_style"):
            raise TypeError(
                f"{deco!r} cannot decorate a link. Between nodes, use _name(...), label(...), or LP_style."
            )
        self.decorations.append(deco)

    def describe(self) -> str:
        parts = [self.source.name or "<unnamed>"]
        parts.extend(repr(item) for item in self.decorations)
        return " >> ".join(parts)

    def __rshift__(self, other: object) -> Any:
        if self.done:
            raise PeriscopeError(">> chain already completed")
        if _is_link_decoration(other):
            self._push(other)
            return self
        target = _as_target(other)
        self.graph._add_edge(self.source, target, list(self.decorations))
        self.done = True
        self.graph._pending.remove(self)
        return LinkRef(target)

    def __repr__(self) -> str:
        return self.describe()


class node:
    """One LangGraph node. Construct with `node(g) >> _name(...) >> NP_action(...)`."""

    def __init__(self, g: graph):
        if not isinstance(g, graph):
            raise TypeError("node() expects a periscope graph, like C++ node(graph)")
        self.graph = g
        self.name: str | None = None
        self._props: dict[str, Any] = {}
        self._create_statement: tuple[str, int] | None = None
        self._sealed = False
        g._nodes.append(self)

    def __rshift__(self, other: object) -> Any:
        statement = user_statement_key()
        if not self._sealed:
            if self._create_statement is None:
                if _is_node_property(other):
                    self._create_statement = statement
                    self._apply_create_prop(other)
                    return self
                self._sealed = True
                return self._link(other)
            if statement == self._create_statement:
                if _is_node_property(other):
                    self._apply_create_prop(other)
                    return self
                raise TypeError(f"{other!r} is not a node property. {_NODE_CREATE}")
            self._sealed = True
        return self._link(other)

    def _apply_create_prop(self, prop: object) -> None:
        key = _property_key(prop)
        if key in self._props:
            raise DuplicatePropertyError(
                f"duplicate replace-strategy property {key} in node(graph) >> chain"
            )
        if isinstance(prop, NameLiteral):
            self._bind_name(prop.value)
            self._props[key] = prop.value
            return
        if isinstance(prop, ClassLiteral):
            self._props[key] = prop.value
            return
        if isinstance(prop, NP_action):
            self._props[key] = prop.fn
            return
        if isinstance(prop, NP_router):
            self._props[key] = prop.fn
            return
        if isinstance(prop, PropEnum):
            self._props[key] = prop
            return
        raise TypeError(f"{prop!r} is not a node property. {_NODE_CREATE}")

    def _bind_name(self, name: str) -> None:
        if name in (LG_START, LG_END):
            raise PeriscopeError(
                f"OP_name {name!r} is reserved by LangGraph ({LG_START!r} / {LG_END!r})"
            )
        existing = self.graph._by_name.get(name)
        if existing is not None and existing is not self:
            self.graph._discard(self)
            raise DuplicateNodeError(
                f"duplicate node {name!r} — this graph already has a node with that OP_name"
            )
        self.graph._by_name[name] = self
        self.name = name

    def _link(self, other: object) -> Any:
        if _is_link_decoration(other):
            return PendingLink(self.graph, self, other)
        if _is_node_property(other):
            raise TypeError(
                f"{other!r} is a node property and only applies in the node(graph) >> create statement. "
                "Put it in that chain, for example "
                '`node(g) >> _name("review") >> NP_action(fn) >> NP_router(router)`.'
            )
        target = _as_target(other)
        self.graph._add_edge(self, target, [])
        return LinkRef(target)

    def __repr__(self) -> str:
        return f"node({self.name!r})" if self.name else "node(<unnamed>)"


class graph:
    """Container of nodes and links. `g >> GP_*` configures it (`>>` means set, as in C++)."""

    def __init__(self):
        self.name: str | None = None
        self.state_schema: Any = None
        self.checkpointer: Any = None
        self.metadata: dict[str, PropEnum] = {}
        self._nodes: list[node] = []
        self._by_name: dict[str, node] = {}
        self._edges: list[Edge] = []
        self._edge_keys: set[tuple[Any, ...]] = set()
        self._pending: list[PendingLink] = []

    def __rshift__(self, other: object) -> graph:
        if isinstance(other, GP_state):
            self.state_schema = other.schema
        elif isinstance(other, GP_checkpointer):
            self.checkpointer = other.checkpointer
        elif isinstance(other, GP_entry):
            target = other.target
            if not isinstance(target, node) or target.graph is not self:
                raise GraphMismatchError("GP_entry node must belong to this graph")
            self._add_edge(START, target, [])
        elif isinstance(other, GP_finish):
            source = other.source
            if not isinstance(source, node) or source.graph is not self:
                raise GraphMismatchError("GP_finish node must belong to this graph")
            self._add_edge(source, END, [])
        elif isinstance(other, NameLiteral):
            self.name = other.value
        elif isinstance(other, PropEnum) and other.key.startswith("GP_"):
            self.metadata[other.key] = other
        else:
            raise TypeError(
                f"graph >> {other!r} is not a graph property. "
                "Expected GP_state, GP_checkpointer, GP_entry, GP_finish, _name, or a GP_* enum."
            )
        return self

    def access(self, name: str) -> node:
        """Look up a node by its OP_name. Raises UnknownNodeError if it is not in this graph."""
        try:
            return self._by_name[name]
        except KeyError:
            raise UnknownNodeError(f"unknown node {name!r}") from None

    def _discard(self, created: node) -> None:
        if created in self._nodes:
            self._nodes.remove(created)
        if created.name is not None and self._by_name.get(created.name) is created:
            del self._by_name[created.name]

    def _add_edge(self, source: Any, target: Any, decorations: list[object]) -> None:
        if isinstance(source, node) and source.graph is not self:
            raise GraphMismatchError(_MISMATCH)
        if isinstance(target, node) and target.graph is not self:
            raise GraphMismatchError(_MISMATCH)
        label_text, style = _fold_decorations(decorations)
        key = (_endpoint_id(source), _endpoint_id(target), label_text)
        if key in self._edge_keys:
            extra = f" labeled {label_text!r}" if label_text is not None else ""
            raise PeriscopeError(f"duplicate edge {_disp(source)} >> {_disp(target)}{extra}")
        self._edge_keys.add(key)
        self._edges.append(Edge(source, target, label_text, style))

    def compile(self, **kwargs: Any) -> Any:
        """Build a `StateGraph` and return its compiled graph.

        Raises DanglingChainError if any `>>` chain stopped on a label or link
        decoration. `checkpointer=` overrides `GP_checkpointer`. Other keyword
        arguments (`interrupt_before`, `interrupt_after`, …) are passed through
        to LangGraph.
        """
        open_chains = [pending for pending in self._pending if not pending.done]
        if open_chains:
            raise DanglingChainError([pending.describe() for pending in open_chains])

        unnamed = [created for created in self._nodes if created.name is None]
        if unnamed:
            raise PeriscopeError(
                f"{len(unnamed)} incomplete node(graph) — give each node a name with "
                '>> _name("...") in its create chain'
            )
        if self.state_schema is None:
            raise PeriscopeError("graph has no GP_state. Configure it with `g >> GP_state(State)`.")

        for created in self._nodes:
            if "NP_action" not in created._props:
                raise PeriscopeError(
                    f"node {created.name!r} has no NP_action. "
                    "Add `>> NP_action(fn)` in its node(graph) create chain."
                )

        if not any(edge.source is START for edge in self._edges):
            raise PeriscopeError("graph has no entry. Write `START >> first` or `g >> GP_entry(first)`.")

        conditional: dict[Any, list[Edge]] = defaultdict(list)
        plain: dict[Any, list[Edge]] = defaultdict(list)
        for edge in self._edges:
            if edge.label is None:
                plain[edge.source].append(edge)
            else:
                conditional[edge.source].append(edge)
        for source in conditional:
            if source in plain:
                labels = ", ".join(repr(edge.label) for edge in conditional[source])
                raise PeriscopeError(
                    f"node {_disp(source)!r} has both unconditional edges and conditional labels "
                    f"({labels}). A label in the >> chain makes that edge conditional."
                )
            if not isinstance(source, node):
                raise PeriscopeError("conditional edges must start from a node, not START or END")

        built = StateGraph(self.state_schema)
        for created in self._nodes:
            built.add_node(created.name, created._props["NP_action"])
        for edge in self._edges:
            if edge.label is None:
                built.add_edge(_endpoint_name(edge.source), _endpoint_name(edge.target))

        for source, edges in conditional.items():
            if not isinstance(source, node):
                raise PeriscopeError("conditional edges must start from a node, not START or END")
            router = source._props.get("NP_router")
            labels = [edge.label for edge in edges]
            if router is None:
                raise PeriscopeError(
                    f"node {source.name!r} has conditional edges {labels} but no NP_router. "
                    "Add >> NP_router(fn) in the node(graph) create chain; "
                    "fn(state) must return one of those labels."
                )
            path_map: dict[str, str] = {}
            for edge in edges:
                if edge.label is None:
                    continue
                dest = _endpoint_name(edge.target)
                previous = path_map.get(edge.label)
                if previous is not None and previous != dest:
                    raise PeriscopeError(
                        f"node {source.name!r} has two destinations for label {edge.label!r}"
                    )
                path_map[edge.label] = dest
            built.add_conditional_edges(
                _endpoint_name(source),
                _guard_router(source.name or "", router, set(path_map)),
                path_map,
            )

        checkpointer = kwargs.pop("checkpointer", self.checkpointer)
        if self.name is not None and "name" not in kwargs:
            kwargs["name"] = self.name
        return built.compile(checkpointer=checkpointer, **kwargs)

    def __repr__(self) -> str:
        return f"graph({self.name!r})" if self.name else "graph()"


def _guard_router(node_name: str, router: Any, labels: set[str]) -> Any:
    def path(state: Any) -> str:
        choice = router(state)
        if choice not in labels:
            expected = ", ".join(repr(item) for item in sorted(labels))
            raise UnknownRouteError(
                f"node {node_name!r} NP_router returned {choice!r}, expected one of {expected}"
            )
        return choice

    return path
