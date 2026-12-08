"""Physical argument slots and the presence of defaulted parameters."""

from dataclasses import dataclass
from difflib import get_close_matches


class NamedArgumentError(ValueError):
    def __init__(self, message, offset, *, suggestions=()):
        super().__init__(message)
        self.offset = offset
        self.suggestions = suggestions

    def __str__(self):
        message = super().__str__()
        if len(self.suggestions) == 1:
            return f"{message}. Did you mean {self.suggestions[0]!r}?"
        return message


def has_named_arguments(arguments):
    return any(argument.name == "NAMED_ARGUMENT" for argument in arguments)


def parameter_names(declarations):
    return tuple(declaration.oplist[1].partition("[")[0] for declaration in declarations)


def bind_named_arguments(arguments, parameters, required, offset):
    """Resolve argument names to parameter indices, keeping the written evaluation order."""
    names = {name: index for index, name in enumerate(parameters)}
    seen = set()
    bound = []
    named = False
    for position, argument in enumerate(arguments):
        if argument.name == "NAMED_ARGUMENT":
            named = True
            name = argument.children[0][0].source
            if name not in names:
                supplied_names = {item.children[0][0].source for item in arguments if item.name == "NAMED_ARGUMENT"}
                unused_names = [
                    label for label, index in names.items() if index not in seen and label not in supplied_names
                ]
                suggestions = get_close_matches(name, unused_names, n=2, cutoff=0.75)
                raise NamedArgumentError(f"unknown parameter {name!r}", argument.offset, suggestions=suggestions)
            index = names[name]
            expression = argument.children[-1][0]
        else:
            if named:
                raise NamedArgumentError("a positional argument cannot follow a named argument", argument.offset)
            index = position
            expression = argument
        if index >= len(parameters):
            raise NamedArgumentError(f"too many positional arguments, expected at most {len(parameters)}", argument.offset)
        if index in seen:
            raise NamedArgumentError(f"parameter {parameters[index]!r} was supplied twice", argument.offset)
        seen.add(index)
        bound.append((index, expression))
    missing = [name for index, name in enumerate(parameters[:required]) if index not in seen]
    if missing:
        required_names = ", ".join(repr(name) for name in missing)
        raise NamedArgumentError(f"missing required parameters {required_names}", offset)
    return tuple(bound)


def ordered_arguments(bound, count):
    ordered = [None] * count
    for index, expression in bound:
        ordered[index] = expression
    return tuple(ordered)


@dataclass(frozen=True, slots=True)
class NamedCall:
    indices: tuple[int, ...]
    widths: tuple[int, ...]


def _signed_word(word):
    return word - (1 << 64) if word >= 1 << 63 else word


@dataclass(frozen=True, slots=True)
class DefaultParameters:
    required: int
    slots: tuple[int, ...]

    @property
    def count(self):
        return len(self.slots) - 1

    @property
    def frame_size(self):
        return self.slots[-1]

    @property
    def mask_words(self):
        return (self.count - self.required + 63) // 64

    def supplied(self, indices):
        words = [0] * self.mask_words
        for index in indices:
            if index >= self.required:
                word, bit = divmod(index - self.required, 64)
                words[word] |= 1 << bit
        return tuple(map(_signed_word, words))

    def positional(self, size):
        size = min(size, self.count)
        return self.supplied(range(size)), self.frame_size - self.slots[size]

    def presence_test(self, offset):
        # Optional parameters occupy one physical slot each.
        word, bit = divmod(offset - self.slots[self.required], 64)
        return word, _signed_word(1 << bit)
