"""Property objects for the Periscope `>>` DSL.

Names follow the C++ library: `OP_name` via `_name` (the UDL `"..."_name`),
`NP_*` node properties, `LP_*` link properties, `GP_*` graph properties.
Python has no user-defined literals, so `"Start"_name` is `_name("Start")`
and `NP_shape::k_rectangle` is `NP_shape.k_rectangle`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from periscope.errors import PeriscopeError


def _text(value: object, spelling: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{spelling} expects a string")
    if value == "":
        raise PeriscopeError(f"{spelling} does not accept an empty string")
    return value


class PropEnum:
    """One enumerator of an NP_*, LP_*, or GP_* property. `>>` stores it by key."""

    def __init__(self, key: str, value: int, qualname: str):
        self.key = key
        self.value = value
        self.qualname = qualname

    def __repr__(self) -> str:
        return self.qualname

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PropEnum) and self.key == other.key and self.value == other.value

    def __hash__(self) -> int:
        return hash((self.key, self.value))

    def __or__(self, other: object) -> PropEnum:
        if not isinstance(other, PropEnum) or other.key != self.key:
            return NotImplemented
        if self.key != "LP_style":
            raise TypeError(f"{self.key} values do not combine with |")
        return PropEnum(self.key, self.value | other.value, f"{self.qualname}|{other.qualname}")


def _enum(key: str, name: str, value: int) -> PropEnum:
    return PropEnum(key, value, f"{key}.{name}")


class NameLiteral:
    """`property_literal<OP_name>`. On a create chain this names the node; on a link it is the route label."""

    key = "OP_name"

    def __init__(self, value: str):
        self.value = value

    def __repr__(self) -> str:
        return f"_name({self.value!r})"


def _name(text: str) -> NameLiteral:
    """Python spelling of C++ `"text"_name`."""
    return NameLiteral(_text(text, '_name()'))


class ClassLiteral:
    """`property_literal<NP_class_def>` — C++ `"..."_class`. Recorded, not executed."""

    key = "NP_class_def"

    def __init__(self, value: str):
        self.value = value

    def __repr__(self) -> str:
        return f"_class({self.value!r})"


def _class(text: str) -> ClassLiteral:
    """Python spelling of C++ `"text"_class`."""
    return ClassLiteral(_text(text, "_class()"))


class label:
    """Runtime edge label. C++ `label{msg}`; edge-only, same as a link `_name`."""

    key = "OP_name"

    def __init__(self, text: str):
        self.value = _text(text, "label()")

    def __repr__(self) -> str:
        return f"label({self.value!r})"


class NP_action:
    """Callable LangGraph runs for this node. `(state) -> dict` (or any StateGraph action)."""

    key = "NP_action"

    def __init__(self, fn: Callable[..., Any]):
        if not callable(fn):
            raise TypeError("NP_action expects a callable")
        self.fn = fn

    def __repr__(self) -> str:
        return f"NP_action({getattr(self.fn, '__name__', repr(self.fn))})"


class NP_router:
    """Callable that selects a conditional label. `(state) -> str`.

    LangGraph runs the node action first, then this path function on the
    updated state. Keep the decision in the state (or derived from it) so
    checkpoint resume re-evaluates the same route.
    """

    key = "NP_router"

    def __init__(self, fn: Callable[..., Any]):
        if not callable(fn):
            raise TypeError("NP_router expects a callable")
        self.fn = fn

    def __repr__(self) -> str:
        return f"NP_router({getattr(self.fn, '__name__', repr(self.fn))})"


class NP_shape:
    """Node shape. Same enumerators as C++ `NP_shape`. Metadata on this backend."""

    k_rectangle = _enum("NP_shape", "k_rectangle", 0)
    k_diamond = _enum("NP_shape", "k_diamond", 1)
    k_parallelogram = _enum("NP_shape", "k_parallelogram", 2)


class LP_style:
    """Link style. Same flags as C++ `LP_style` (bitwise-or). Recorded, not drawn."""

    k_solid = _enum("LP_style", "k_solid", 0)
    k_dashed = _enum("LP_style", "k_dashed", 1)
    k_bold_solid = _enum("LP_style", "k_bold_solid", 2)
    k_arrow_mask = _enum("LP_style", "k_arrow_mask", 0x100000)
    k_solid_arrow = _enum("LP_style", "k_solid_arrow", 0 | 0x100000)
    k_dashed_arrow = _enum("LP_style", "k_dashed_arrow", 1 | 0x100000)


class GP_state:
    """State schema passed to `StateGraph`. C++ has no analogue; the prefix matches `GP_*`."""

    def __init__(self, schema: Any):
        if schema is None:
            raise TypeError("GP_state requires a state schema")
        self.schema = schema

    def __repr__(self) -> str:
        return f"GP_state({getattr(self.schema, '__name__', repr(self.schema))})"


class GP_checkpointer:
    """Checkpointer forwarded to `CompiledStateGraph.compile`."""

    def __init__(self, checkpointer: Any):
        if checkpointer is None:
            raise TypeError("GP_checkpointer requires a checkpointer")
        self.checkpointer = checkpointer

    def __repr__(self) -> str:
        return f"GP_checkpointer({type(self.checkpointer).__name__})"


class GP_entry:
    """Graph-level `START >> node`. Same edge as writing the chain."""

    def __init__(self, target: Any):
        self.target = target

    def __repr__(self) -> str:
        return f"GP_entry({self.target!r})"


class GP_finish:
    """Graph-level `node >> END`."""

    def __init__(self, source: Any):
        self.source = source

    def __repr__(self) -> str:
        return f"GP_finish({self.source!r})"


class GP_type:
    """Mermaid chart type. Accepted so a C++ config line still parses; not executed."""

    k_flowchart = _enum("GP_type", "k_flowchart", 0)
    k_sequence = _enum("GP_type", "k_sequence", 1)
    k_gantt = _enum("GP_type", "k_gantt", 2)


class GP_output_format:
    k_mermaid = _enum("GP_output_format", "k_mermaid", 0)
    k_markdown = _enum("GP_output_format", "k_markdown", 1)


class GP_flowchart_direction:
    k_top_to_down = _enum("GP_flowchart_direction", "k_top_to_down", 0)
    k_down_to_top = _enum("GP_flowchart_direction", "k_down_to_top", 1)
    k_left_to_right = _enum("GP_flowchart_direction", "k_left_to_right", 2)
    k_right_to_left = _enum("GP_flowchart_direction", "k_right_to_left", 3)


class GP_sequence_show_number:
    k_off = _enum("GP_sequence_show_number", "k_off", 0)
    k_on = _enum("GP_sequence_show_number", "k_on", 1)


class GP_date_format:
    k_month_day = _enum("GP_date_format", "k_month_day", 0)
    k_hour_minute = _enum("GP_date_format", "k_hour_minute", 1)
