"""Periscope >> DSL. `node(g) >> props` is one statement; a later statement links.
A `_name` / `label` before the destination is conditional, chosen by `NP_router`.
"""

from __future__ import annotations

import io
import sys
import tokenize
from typing import Any

from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph

_MISMATCH = "Cannot link nodes that do not belong to the same graph"
_SKIP_TOKENS = {
    tokenize.ENCODING, tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT,
    tokenize.ENDMARKER, tokenize.INDENT, tokenize.DEDENT,
}


class PeriscopeError(Exception):
    pass


class DanglingChainError(PeriscopeError):
    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in self.chains)
        super().__init__(
            "incomplete >> chain — a label or link has no destination "
            "(write `a >> props >> b`, not `a >> props`):\n" + listing
        )


DuplicateNodeError = type("DuplicateNodeError", (PeriscopeError,), {})
DuplicatePropertyError = type("DuplicatePropertyError", (PeriscopeError,), {})
UnknownNodeError = type("UnknownNodeError", (PeriscopeError,), {})
UnknownRouteError = type("UnknownRouteError", (PeriscopeError,), {})
GraphMismatchError = type("GraphMismatchError", (PeriscopeError,), {})


class PropEnum:
    def __init__(self, key: str, value: int, qualname: str):
        self.key, self.value, self.qualname = key, value, qualname

    def __repr__(self) -> str:
        return self.qualname

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PropEnum) and (self.key, self.value) == (other.key, other.value)

    def __hash__(self) -> int:
        return hash((self.key, self.value))

    def __or__(self, other: object) -> PropEnum:
        if not isinstance(other, PropEnum) or other.key != self.key:
            return NotImplemented
        if self.key != "LP_style":
            raise TypeError(f"{self.key} values do not combine with |")
        return PropEnum(self.key, self.value | other.value, f"{self.qualname}|{other.qualname}")


def _ns(key: str, items: tuple[tuple[str, int], ...]) -> type:
    ns = type(key, (), {})
    for name, value in items:
        setattr(ns, name, PropEnum(key, value, f"{key}.{name}"))
    return ns


NP_shape = _ns("NP_shape", (("k_rectangle", 0), ("k_diamond", 1), ("k_parallelogram", 2)))
LP_style = _ns("LP_style", (
    ("k_solid", 0), ("k_dashed", 1), ("k_bold_solid", 2), ("k_arrow_mask", 0x100000),
    ("k_solid_arrow", 0x100000), ("k_dashed_arrow", 0x100001),
))
GP_type = _ns("GP_type", (("k_flowchart", 0), ("k_sequence", 1), ("k_gantt", 2)))
GP_output_format = _ns("GP_output_format", (("k_mermaid", 0), ("k_markdown", 1)))
GP_flowchart_direction = _ns("GP_flowchart_direction", (
    ("k_top_to_down", 0), ("k_down_to_top", 1), ("k_left_to_right", 2), ("k_right_to_left", 3),
))
GP_sequence_show_number = _ns("GP_sequence_show_number", (("k_off", 0), ("k_on", 1)))
GP_date_format = _ns("GP_date_format", (("k_month_day", 0), ("k_hour_minute", 1)))


def _text(value: object, spelling: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{spelling} expects a string")
    if value == "":
        raise PeriscopeError(f"{spelling} does not accept an empty string")
    return value


def _literal(cls_name: str, key: str, spelling: str) -> type:
    shown = spelling[:-2]

    def __init__(self, text: str) -> None:
        self.value = _text(text, spelling)

    def __repr__(self) -> str:
        return f"{shown}({self.value!r})"

    return type(cls_name, (), {"key": key, "__init__": __init__, "__repr__": __repr__})


NameLiteral = _literal("NameLiteral", "OP_name", "_name()")
ClassLiteral = _literal("ClassLiteral", "NP_class_def", "_class()")
label = _literal("label", "OP_name", "label()")


def _name(text: str) -> NameLiteral:
    return NameLiteral(text)


def _class(text: str) -> ClassLiteral:
    return ClassLiteral(text)


def _fn_prop(cls_name: str) -> type:
    def __init__(self, fn: Any) -> None:
        if not callable(fn):
            raise TypeError(f"{cls_name} expects a callable")
        self.fn = fn

    return type(cls_name, (), {"key": cls_name, "__init__": __init__})


NP_action = _fn_prop("NP_action")
NP_router = _fn_prop("NP_router")


def _holder(cls_name: str, field: str, reject_none: str | None = None) -> type:
    def __init__(self, value: Any) -> None:
        if reject_none and value is None:
            raise TypeError(reject_none)
        setattr(self, field, value)

    return type(cls_name, (), {"__init__": __init__})


GP_state = _holder("GP_state", "schema", "GP_state requires a state schema")
GP_checkpointer = _holder("GP_checkpointer", "checkpointer", "GP_checkpointer requires a checkpointer")
GP_entry = _holder("GP_entry", "target")
GP_finish = _holder("GP_finish", "source")


def _is_node_prop(obj: object) -> bool:
    return isinstance(obj, (NameLiteral, ClassLiteral, NP_action, NP_router)) or (
        isinstance(obj, PropEnum) and obj.key.startswith("NP_")
    )


def _is_link(obj: object) -> bool:
    return isinstance(obj, (NameLiteral, label)) or (isinstance(obj, PropEnum) and obj.key.startswith("LP_"))


def _statement_start(filename: str, lineno: int) -> int:
    """Physical line -> start of its Python statement (brackets and continuations included)."""
    try:
        with open(filename, encoding="utf-8") as handle:
            source = handle.read()
    except OSError:
        return lineno
    line_of: dict[int, int] = {}
    start, begun = 1, False
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    except tokenize.TokenError:
        return lineno
    for tok in tokens:
        if tok.type == tokenize.NEWLINE:
            begun = False
            continue
        if tok.type in _SKIP_TOKENS:
            continue
        if not begun:
            start, begun = tok.start[0], True
        line_of.setdefault(tok.start[0], start)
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
    def __init__(self, target: Any):
        self.target = target

    def __rshift__(self, other: object) -> Any:
        return self.target >> other


class _Start:
    def __repr__(self) -> str:
        return "START"

    def __rshift__(self, other: object) -> LinkRef:
        if _is_link(other) or _is_node_prop(other):
            raise TypeError("START only supports unconditional edges (`START >> node`)")
        target = _as_target(other)
        if not isinstance(target, node):
            raise PeriscopeError("START only supports unconditional edges (`START >> node`)")
        target.graph._add_edge(START, target, None)
        return LinkRef(target)


class _End:
    def __repr__(self) -> str:
        return "END"

    def __rshift__(self, other: object) -> Any:
        raise PeriscopeError("END cannot be the source of a >> chain")


START, END = _Start(), _End()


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
            f"bare string {obj!r} is not a node. Pass the node object, or use _name(...) / label(...) for a conditional label."
        )
    raise TypeError(f"expected a node, START, or END, got {obj!r}")


def _eid(endpoint: Any) -> tuple[Any, ...]:
    return ("start",) if endpoint is START else ("end",) if endpoint is END else ("node", id(endpoint))


def _lg(endpoint: Any) -> str:
    if endpoint is START:
        return LG_START
    if endpoint is END:
        return LG_END
    if isinstance(endpoint, node) and endpoint.name:
        return endpoint.name
    raise PeriscopeError(f"edge endpoint {endpoint!r} has no OP_name")


def _disp(endpoint: Any) -> str:
    return (endpoint.name or "<unnamed>") if isinstance(endpoint, node) else repr(endpoint)


class PendingLink:
    def __init__(self, owner: graph, source: node, first: object):
        self.graph, self.source, self.decos, self.label = owner, source, [], None
        self._push(first)
        owner._pending.append(self)

    def _push(self, deco: object) -> None:
        if isinstance(deco, (NameLiteral, label)):
            if self.label is not None:
                raise DuplicatePropertyError(
                    'duplicate replace-strategy property OP_name in >> chain (not `_name` together with `label`)'
                )
            self.label = deco.value
        elif not (isinstance(deco, PropEnum) and deco.key == "LP_style"):
            raise TypeError(f"{deco!r} cannot decorate a link. Use _name(...), label(...), or LP_style.")
        self.decos.append(deco)

    def describe(self) -> str:
        return " >> ".join([self.source.name or "<unnamed>", *(repr(item) for item in self.decos)])

    def __rshift__(self, other: object) -> Any:
        if self not in self.graph._pending:
            raise PeriscopeError(">> chain already completed")
        if _is_link(other):
            self._push(other)
            return self
        target = _as_target(other)
        self.graph._add_edge(self.source, target, self.label)
        self.graph._pending.remove(self)
        return LinkRef(target)


class node:
    def __init__(self, g: graph):
        if not isinstance(g, graph):
            raise TypeError("node() expects a periscope graph, like C++ node(graph)")
        self.graph, self.name, self._props = g, None, {}
        self._create_statement: tuple[str, int] | None = None
        self._sealed = False
        g._nodes.append(self)

    def __rshift__(self, other: object) -> Any:
        statement = _user_statement()
        if not self._sealed:
            if self._create_statement is None and _is_node_prop(other):
                self._create_statement = statement
                self._apply(other)
                return self
            if self._create_statement == statement:
                if not _is_node_prop(other):
                    raise TypeError(f"{other!r} is not a node property. node(graph) >> accepts _name, _class, NP_shape, NP_action, NP_router.")
                self._apply(other)
                return self
            self._sealed = True
        return self._link(other)

    def _apply(self, prop: Any) -> None:
        if prop.key in self._props:
            raise DuplicatePropertyError(f"duplicate replace-strategy property {prop.key} in node(graph) >> chain")
        if isinstance(prop, NameLiteral):
            if prop.value in (LG_START, LG_END):
                raise PeriscopeError(f"OP_name {prop.value!r} is reserved by LangGraph")
            if prop.value in self.graph._by_name:
                self.graph._nodes.remove(self)
                raise DuplicateNodeError(f"duplicate node {prop.value!r} — this graph already has a node with that OP_name")
            self.graph._by_name[prop.value] = self
            self.name = prop.value
            self._props[prop.key] = prop.value
        elif isinstance(prop, (NP_action, NP_router)):
            self._props[prop.key] = prop.fn
        else:
            self._props[prop.key] = prop.value if isinstance(prop, ClassLiteral) else prop

    def _link(self, other: object) -> Any:
        if _is_link(other):
            return PendingLink(self.graph, self, other)
        if _is_node_prop(other):
            raise TypeError(f"{other!r} is a node property and only applies in the node(graph) >> create statement.")
        target = _as_target(other)
        self.graph._add_edge(self, target, None)
        return LinkRef(target)


class graph:
    def __init__(self) -> None:
        self.name = None
        self.state_schema = None
        self.checkpointer = None
        self.metadata: dict[str, PropEnum] = {}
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
        elif isinstance(other, NameLiteral):
            self.name = other.value
        elif isinstance(other, PropEnum) and other.key.startswith("GP_"):
            self.metadata[other.key] = other
        else:
            raise TypeError(f"graph >> {other!r} is not a graph property (GP_state, GP_checkpointer, GP_entry, GP_finish, _name, GP_*).")
        return self

    def _own(self, item: object, spelling: str) -> None:
        if not isinstance(item, node) or item.graph is not self:
            raise GraphMismatchError(f"{spelling} node must belong to this graph")

    def access(self, name: str) -> node:
        try:
            return self._by_name[name]
        except KeyError:
            raise UnknownNodeError(f"unknown node {name!r}") from None

    def _add_edge(self, source: Any, target: Any, label_text: str | None) -> None:
        for endpoint in (source, target):
            if isinstance(endpoint, node) and endpoint.graph is not self:
                raise GraphMismatchError(_MISMATCH)
        key = (_eid(source), _eid(target), label_text)
        if key in self._edge_keys:
            extra = f" labeled {label_text!r}" if label_text is not None else ""
            raise PeriscopeError(f"duplicate edge {_disp(source)} >> {_disp(target)}{extra}")
        self._edge_keys.add(key)
        self._edges.append((source, target, label_text))

    def compile(self, **kwargs: Any) -> Any:
        if self._pending:
            raise DanglingChainError([pending.describe() for pending in self._pending])
        unnamed = [created for created in self._nodes if created.name is None]
        if unnamed:
            raise PeriscopeError(f"{len(unnamed)} incomplete node(graph) — give each node a name with >> _name(\"...\")")
        if self.state_schema is None:
            raise PeriscopeError("graph has no GP_state. Configure it with `g >> GP_state(State)`.")
        for created in self._nodes:
            if "NP_action" not in created._props:
                raise PeriscopeError(f"node {created.name!r} has no NP_action. Add >> NP_action(fn) in its create chain.")
        if not any(source is START for source, _, _ in self._edges):
            raise PeriscopeError("graph has no entry. Write `START >> first` or `g >> GP_entry(first)`.")
        conditional: dict[Any, list[tuple[Any, str]]] = {}
        plain: set[Any] = set()
        for source, target, label_text in self._edges:
            (plain.add(source) if label_text is None else conditional.setdefault(source, []).append((target, label_text)))
        for source, edges in conditional.items():
            if source in plain:
                labels = ", ".join(repr(text) for _, text in edges)
                raise PeriscopeError(f"node {_disp(source)!r} has both unconditional edges and conditional labels ({labels}).")
            if not isinstance(source, node):
                raise PeriscopeError("conditional edges must start from a node, not START or END")
        built = StateGraph(self.state_schema)
        for created in self._nodes:
            built.add_node(created.name, created._props["NP_action"])
        for source, target, label_text in self._edges:
            if label_text is None:
                built.add_edge(_lg(source), _lg(target))
        for source, edges in conditional.items():
            router = source._props.get("NP_router")
            if router is None:
                raise PeriscopeError(
                    f"node {source.name!r} has conditional edges {[text for _, text in edges]} but no NP_router. "
                    "Add >> NP_router(fn); fn(state) must return one of those labels."
                )
            path_map: dict[str, str] = {}
            for target, label_text in edges:
                dest = _lg(target)
                if label_text in path_map and path_map[label_text] != dest:
                    raise PeriscopeError(f"node {source.name!r} has two destinations for label {label_text!r}")
                path_map[label_text] = dest
            built.add_conditional_edges(_lg(source), _guard(source.name, router, set(path_map)), path_map)
        if self.name is not None and "name" not in kwargs:
            kwargs["name"] = self.name
        return built.compile(checkpointer=kwargs.pop("checkpointer", self.checkpointer), **kwargs)


def _guard(node_name: str, router: Any, labels: set[str]) -> Any:
    def path(state: Any) -> str:
        choice = router(state)
        if choice not in labels:
            expected = ", ".join(repr(item) for item in sorted(labels))
            raise UnknownRouteError(f"node {node_name!r} NP_router returned {choice!r}, expected one of {expected}")
        return choice
    return path


__all__ = [
    "END", "START", "DanglingChainError", "DuplicateNodeError", "DuplicatePropertyError",
    "GP_checkpointer", "GP_date_format", "GP_entry", "GP_finish", "GP_flowchart_direction",
    "GP_output_format", "GP_sequence_show_number", "GP_state", "GP_type", "GraphMismatchError",
    "LP_style", "NP_action", "NP_router", "NP_shape", "PeriscopeError", "UnknownNodeError",
    "UnknownRouteError", "_class", "_name", "graph", "label", "node",
]
