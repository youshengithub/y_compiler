"""The checked template syntax shared by Y source and the VM."""

from dataclasses import dataclass
import re


FORMAT_TAGS = {"int": ord("i"), "real": ord("r"), "bool": ord("b"), "text": ord("t")}
_BRACE = re.compile(r"[{}]")
_NAMED_FIELD = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class NamedFormatField:
    name: str


def format_chunks(pattern, *, named=False):
    """Yield literals, positional placeholders as None, and named fields when enabled."""
    cursor = 0
    while brace := _BRACE.search(pattern, cursor):
        start = brace.start()
        if start > cursor:
            yield pattern[cursor:start]
        pair = pattern[start:start + 2]
        if pair == "{}":
            yield None
        elif pair in {"{{", "}}"}:
            yield pair[0]
        elif named and (field := _NAMED_FIELD.match(pattern, start)):
            yield NamedFormatField(field[1])
            cursor = field.end()
            continue
        else:
            raise ValueError("text format requires {}, {{ or }} at each brace")
        cursor = start + 2
    if cursor < len(pattern):
        yield pattern[cursor:]


def format_argument_slots(pattern, names):
    """Validate literal fields and map each supplied argument to its output occurrences."""
    chunks = tuple(format_chunks(pattern, named=True))
    positional = [index for index, name in enumerate(names) if name is None]
    required = sum(chunk is None for chunk in chunks)
    if required != len(positional):
        qualifier = "positional " if any(name is not None for name in names) else ""
        raise ValueError(f"format pattern expects {required} {qualifier}values, got {len(positional)}")
    named = {name: index for index, name in enumerate(names) if name is not None}
    slots = [[] for _ in names]
    arguments = iter(positional)
    field = 0
    rewritten = []
    for chunk in chunks:
        if isinstance(chunk, str):
            rewritten.append(chunk.replace("{", "{{").replace("}", "}}"))
            continue
        if chunk is None:
            index = next(arguments)
        else:
            if chunk.name not in named:
                raise ValueError(f"format pattern needs a value named {chunk.name!r}")
            index = named[chunk.name]
        slots[index].append(field)
        rewritten.append("{}")
        field += 1
    unused = next((name for name, indices in zip(names, slots, strict=True) if not indices), None)
    if unused is not None:
        raise ValueError(f"format value {unused!r} has no placeholder")
    return "".join(rewritten), slots
