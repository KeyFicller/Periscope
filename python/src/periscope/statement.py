"""Find which source statement a `>>` call belongs to.

C++ overloads `>>` on an rvalue create-seed (`node(g) >> props`) versus an
lvalue node (`node& >>` starts an edge). Python has no rvalue/lvalue
overload, so the create chain is the single statement that contains
`node(g) >> ...`. A `>>` in a later statement is a link.
"""

from __future__ import annotations

import os
import sys

_cache: dict[tuple[str, int, int], list[int]] = {}


def statement_start(filename: str, lineno: int) -> int:
    """1-based line where the statement containing `lineno` begins."""
    try:
        stat = os.stat(filename)
    except OSError:
        return lineno
    key = (filename, stat.st_mtime_ns, stat.st_size)
    starts = _cache.get(key)
    if starts is None:
        try:
            with open(filename, encoding="utf-8") as handle:
                lines = handle.readlines()
        except OSError:
            return lineno
        starts = _statement_starts(lines)
        _cache[key] = starts
    if lineno < 1 or lineno >= len(starts):
        return lineno
    return starts[lineno]


def user_statement_key() -> tuple[str, int]:
    """(filename, statement start) of the nearest caller outside this package."""
    frame = sys._getframe(1).f_back
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if module == "periscope" or module.startswith("periscope."):
            frame = frame.f_back
            continue
        filename = frame.f_code.co_filename
        return (filename, statement_start(filename, frame.f_lineno))
    return ("<unknown>", -1)


def _statement_starts(lines: list[str]) -> list[int]:
    starts = [0] * (len(lines) + 1)
    depth = 0
    quote: str | None = None
    escape = False
    continued = False
    current = 1
    for index, line in enumerate(lines, start=1):
        if depth == 0 and quote is None and not continued:
            current = index
        starts[index] = current
        continued = False
        i = 0
        length = len(line)
        while i < length:
            if quote is not None:
                if escape:
                    escape = False
                    i += 1
                    continue
                if line.startswith(quote, i):
                    i += len(quote)
                    quote = None
                    continue
                if len(quote) == 1 and line[i] == "\\":
                    escape = True
                    i += 1
                    continue
                i += 1
                continue
            char = line[i]
            if char == "#":
                break
            if char in "'\"":
                if line.startswith(char * 3, i):
                    quote = char * 3
                    i += 3
                else:
                    quote = char
                    i += 1
                continue
            if char in "([{":
                depth += 1
            elif char in ")]}":
                if depth > 0:
                    depth -= 1
            elif char == "\\":
                rest = line[i + 1 :]
                if rest.strip() == "" or rest.lstrip().startswith("#"):
                    continued = True
                    break
            i += 1
    return starts
