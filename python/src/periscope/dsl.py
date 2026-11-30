"""Periscope >> DSL compiled to a LangGraph StateGraph.

`node(g) >> _name >> NP_action >> NP_router` is one statement. A later
statement links nodes. A `_name` or `label` before the destination is a
conditional edge; `NP_router` selects the label from state.

Shapes, link styles, class colors, and Mermaid chart enums are C++ only.
"""

from __future__ import annotations

import io
import sys
import tokenize
from typing import Any

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph

_SKIP = {
    tokenize.ENCODING,
    tokenize.NL,
    tokenize.COMMENT,
    tokenize.ENDMARKER,
    tokenize.INDENT,
    tokenize.DEDENT,
}


class PeriscopeError(Exception):
    """A graph that cannot be built or routed."""


class DanglingChainError(PeriscopeError):
    """A `>>` chain stopped on a label and never reached a destination."""

    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in chains)
        super().__init__(
            "incomplete >> chain — a label has no destination "
            f"(write `a >> _name(...) >> b`, not `a >> _name(...)`):\n{listing}"
        )


def _text(value: object, spelling: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{spelling} expects a string")
    if value == "":
        raise PeriscopeError(f"{spelling} does not accept an empty string")
    return value


class _Name:
    """Node name in a create chain, or a conditional label on a link."""

    key = "OP_name"

    def __init__(self, value: str):
        self.value = value

    def __repr__(self) -> str:
        return f"_name({self.value!r})"


def _name(text: str) -> _Name:
    return _Name(_text(text, "_name()"))


class label:
    """Runtime conditional label. Edge-only, same route key as `_name`."""

    key = "OP_name"

    def __init__(self, text: str):
        self.value = _text(text, "label()")

    def __repr__(self) -> str:
        return f"label({self.value!r})"


class NP_action:
    def __init__(self, fn: Any):
        if not callable(fn):
            raise TypeError("NP_action expects a callable")
        self.fn = fn


class NP_router:
    def __init__(self, fn: Any):
        if not callable(fn):
            raise TypeError("NP_router expects a callable")
        self.fn = fn


class GP_state:
    def __init__(self, schema: Any):
        if schema is None:
            raise TypeError("GP_state requires a state schema")
        self.schema = schema


class GP_checkpointer:
    def __init__(self, checkpointer: Any):
        if checkpointer is None:
            raise TypeError("GP_checkpointer requires a checkpointer")
        self.checkpointer = checkpointer


class GP_entry:
    def __init__(self, target: Any):
        self.target = target


class GP_finish:
    def __init__(self, source: Any):
        self.source = source


def _is_node_prop(obj: object) -> bool:
    return isinstance(obj, (_Name, NP_action, NP_router))


def _is_label(obj: object) -> bool:
    return isinstance(obj, (_Name, label))


def _statement_start(filename: str, lineno: int) -> int:
    """Map a physical line to the start line of its Python statement."""
    try:
        with open(filename, encoding="utf-8") as handle:
            source = handle.read()
    except OSError:
        return lineno
    line_of: dict[int, int] = {}
    start, begun = 1, False
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type == tokenize.NEWLINE:
                begun = False
            elif tok.type not in _SKIP:
                if not begun:
                    start, begun = tok.start[0], True
                line_of.setdefault(tok.start[0], start)
    except tokenize.TokenError:
        return lineno
    return line_of.get(lineno, lineno)


def _user_statement() -> tuple[str, int]:
    frame = sys._getframe(1).f_back
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if module != "periscope" and not module.startswith("periscope."):
            filename = frame.f_code.co_filename
            return filename, _statement_start(filename, frame.f_lineno)
        frame = frame.f_back
    return "<unknown>", -1


class LinkRef:
    """`a >> b` continues the next `>>` from b."""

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
        if _is_label(other) or _is_node_prop(other):
            raise TypeError("START only supports unconditional edges (`START >> node`)")
        target = _as_target(other)
        if not isinstance(target, node):
            raise PeriscopeError("START only supports unconditional edges (`START >> node`)")
        target.graph._add_edge(START, target, None)
        return LinkRef(target)


START, END = _Sentinel("START"), _Sentinel("END")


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
    raise TypeError(f"expected a node, START, or END, got {obj!r}")


def _langgraph_name(endpoint: Any) -> str:
    if endpoint is START:
        return LG_START
    if endpoint is END:
        return LG_END
    if isinstance(endpoint, node) and endpoint.name:
        return endpoint.name
    raise PeriscopeError(f"edge endpoint {endpoint!r} has no OP_name")


def _show(endpoint: Any) -> str:
    if isinstance(endpoint, node):
        return endpoint.name or "<unnamed>"
    return repr(endpoint)


class PendingLink:
    """A label waiting for a destination. compile() rejects it if none arrives."""

    def __init__(self, owner: graph, source: node, first: _Name | label):
        self.graph = owner
        self.source = source
        self.decos: list[_Name | label] = []
        self.label: str | None = None
        self._push(first)
        owner._pending.append(self)

    def _push(self, deco: object) -> None:
        if not isinstance(deco, (_Name, label)):
            raise TypeError(f"{deco!r} cannot decorate a link. Use _name(...) or label(...).")
        if self.label is not None:
            raise PeriscopeError(
                "duplicate OP_name in >> chain (not `_name` together with `label`)"
            )
        self.label = deco.value
        self.decos.append(deco)

    def describe(self) -> str:
        parts = [self.source.name or "<unnamed>", *(repr(item) for item in self.decos)]
        return " >> ".join(parts)

    def __rshift__(self, other: object) -> Any:
        if self not in self.graph._pending:
            raise PeriscopeError(">> chain already completed")
        if _is_label(other):
            self._push(other)
            return self
        target = _as_target(other)
        self.graph._add_edge(self.source, target, self.label)
        self.graph._pending.remove(self)
        return LinkRef(target)


class node:
    """Construct with `node(g) >> _name(...) >> NP_action(...)` in one statement."""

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
        statement = _user_statement()
        in_create = not self._sealed and (
            self._create_statement is None or self._create_statement == statement
        )
        if in_create and _is_node_prop(other):
            if self._create_statement is None:
                self._create_statement = statement
            self._apply(other)
            return self
        if in_create and self._create_statement == statement:
            raise TypeError(
                f"{other!r} is not a node property. "
                "node(graph) >> accepts _name, NP_action, and NP_router."
            )
        self._sealed = True
        return self._link(other)

    def _apply(self, prop: _Name | NP_action | NP_router) -> None:
        key = "OP_name" if isinstance(prop, _Name) else type(prop).__name__
        if key in self._props:
            raise PeriscopeError(f"duplicate {key} in node(graph) >> chain")
        if isinstance(prop, _Name):
            if prop.value in (LG_START, LG_END):
                raise PeriscopeError(f"OP_name {prop.value!r} is reserved by LangGraph")
            if prop.value in self.graph._by_name:
                self.graph._nodes.remove(self)
                raise PeriscopeError(
                    f"duplicate node {prop.value!r} — this graph already has a node with that OP_name"
                )
            self.graph._by_name[prop.value] = self
            self.name = prop.value
            self._props[key] = prop.value
        else:
            self._props[key] = prop.fn

    def _link(self, other: object) -> Any:
        if _is_label(other):
            return PendingLink(self.graph, self, other)
        if _is_node_prop(other):
            raise TypeError(f"{other!r} only applies in the node(graph) >> create statement.")
        target = _as_target(other)
        self.graph._add_edge(self, target, None)
        return LinkRef(target)


class graph:
    """`g >> GP_state / GP_checkpointer / GP_entry / GP_finish` configures the graph."""

    def __init__(self) -> None:
        self.state_schema: Any = None
        self.checkpointer: Any = None
        self._nodes: list[node] = []
        self._by_name: dict[str, node] = {}
        self._edges: list[tuple[Any, Any, str | None]] = []
        self._edge_keys: set[tuple[Any, ...]] = set()
        self._pending: list[PendingLink] = []

    def __rshift__(self, other: object) -> graph:
        if isinstance(other, GP_state):
            self.state_schema = other.schema
        elif isinstance(other, GP_checkpointer):
            self.checkpointer = other.checkpointer
        elif isinstance(other, GP_entry):
            self._own(other.target, "GP_entry")
            self._add_edge(START, other.target, None)
        elif isinstance(other, GP_finish):
            self._own(other.source, "GP_finish")
            self._add_edge(other.source, END, None)
        else:
            raise TypeError(
                f"graph >> {other!r} is not a graph property. "
                "Expected GP_state, GP_checkpointer, GP_entry, or GP_finish."
            )
        return self

    def _own(self, item: object, spelling: str) -> None:
        if not isinstance(item, node) or item.graph is not self:
            raise PeriscopeError(f"{spelling} node must belong to this graph")

    def access(self, name: str) -> node:
        try:
            return self._by_name[name]
        except KeyError:
            raise PeriscopeError(f"unknown node {name!r}") from None

    def _add_edge(self, source: Any, target: Any, label_text: str | None) -> None:
        for endpoint in (source, target):
            if isinstance(endpoint, node) and endpoint.graph is not self:
                raise PeriscopeError("Cannot link nodes that do not belong to the same graph")
        identity = (
            id(source) if isinstance(source, node) else source,
            id(target) if isinstance(target, node) else target,
            label_text,
        )
        if identity in self._edge_keys:
            extra = f" labeled {label_text!r}" if label_text is not None else ""
            raise PeriscopeError(f"duplicate edge {_show(source)} >> {_show(target)}{extra}")
        self._edge_keys.add(identity)
        self._edges.append((source, target, label_text))

    def compile(self, **kwargs: Any) -> Any:
        """Return a compiled LangGraph graph. Extra keywords pass through, including interrupt_*."""
        if self._pending:
            raise DanglingChainError([pending.describe() for pending in self._pending])
        unnamed = [created for created in self._nodes if not created.name]
        if unnamed:
            raise PeriscopeError(
                f"{len(unnamed)} incomplete node(graph) — name each node with >> _name(\"...\")"
            )
        if self.state_schema is None:
            raise PeriscopeError("graph has no GP_state. Configure it with `g >> GP_state(State)`.")
        missing = [created.name for created in self._nodes if "NP_action" not in created._props]
        if missing:
            raise PeriscopeError(
                f"node {missing[0]!r} has no NP_action. Add >> NP_action(fn) in its create chain."
            )
        if not any(source is START for source, _, _ in self._edges):
            raise PeriscopeError("graph has no entry. Write `START >> first` or `g >> GP_entry(first)`.")

        conditional: dict[Any, list[tuple[Any, str]]] = {}
        plain: set[Any] = set()
        for source, target, label_text in self._edges:
            if label_text is None:
                plain.add(source)
            else:
                conditional.setdefault(source, []).append((target, label_text))
        for source, edges in conditional.items():
            if source in plain:
                labels = ", ".join(repr(text) for _, text in edges)
                raise PeriscopeError(
                    f"node {_show(source)!r} has both an unconditional edge and conditional labels ({labels})."
                )
            if not isinstance(source, node):
                raise PeriscopeError("conditional edges must start from a node, not START or END")

        built = StateGraph(self.state_schema)
        for created in self._nodes:
            built.add_node(created.name, created._props["NP_action"])
        for source, target, label_text in self._edges:
            if label_text is None:
                built.add_edge(_langgraph_name(source), _langgraph_name(target))
        for source, edges in conditional.items():
            router = source._props.get("NP_router")
            if router is None:
                labels = [text for _, text in edges]
                raise PeriscopeError(
                    f"node {source.name!r} has conditional edges {labels} but no NP_router. "
                    "Add >> NP_router(fn); fn(state) must return one of those labels."
                )
            path_map: dict[str, str] = {}
            for target, label_text in edges:
                dest = _langgraph_name(target)
                if label_text in path_map and path_map[label_text] != dest:
                    raise PeriscopeError(
                        f"node {source.name!r} has two destinations for label {label_text!r}"
                    )
                path_map[label_text] = dest
            built.add_conditional_edges(
                _langgraph_name(source),
                _guard(source.name, router, set(path_map)),
                path_map,
            )
        checkpointer = kwargs.pop("checkpointer", self.checkpointer)
        return built.compile(checkpointer=checkpointer, **kwargs)


def _guard(node_name: str, router: Any, labels: set[str]):
    def path(state: Any) -> str:
        choice = router(state)
        if choice not in labels:
            expected = ", ".join(repr(item) for item in sorted(labels))
            raise PeriscopeError(
                f"node {node_name!r} NP_router returned {choice!r}, expected one of {expected}"
            )
        return choice

    return path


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
