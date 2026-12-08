"""Invoke explicitly supplied local C libraries from the VM."""

from contextlib import ExitStack
import ctypes
from dataclasses import dataclass
from pathlib import Path
import sys

from ..foreign_types import ForeignBuffer, ForeignReference
from . import float64


class ForeignBindingError(ValueError):
    """A dynamic library, symbol, or VM call could not be used."""


class _Float32(ctypes.c_float):
    pass


class _Float64(ctypes.c_double):
    pass


# Returning a ctypes subclass preserves the representation until the VM converts
# it to a cell. A ctypes float converted first to Python float could lose bits.
_TYPES = {f"{sign}{width}": getattr(ctypes, f"c_{prefix}int{width}")
          for sign, prefix in (("i", ""), ("u", "u"))
          for width in (8, 16, 32, 64)}
_TYPES.update(
    void=None, bool=ctypes.c_bool, short=ctypes.c_short, ushort=ctypes.c_ushort,
    c_int=ctypes.c_int, c_uint=ctypes.c_uint, long=ctypes.c_long, ulong=ctypes.c_ulong,
    llong=ctypes.c_longlong, ullong=ctypes.c_ulonglong, size_t=ctypes.c_size_t,
    ptrdiff_t=ctypes.c_ssize_t, intptr_t=ctypes.c_ssize_t, uintptr_t=ctypes.c_size_t,
    f32=_Float32, f64=_Float64, real32=_Float32, real=_Float64,
)
_SIGNED_PLATFORM_TYPES = {"short", "c_int", "long", "llong", "ptrdiff_t", "intptr_t"}
_TEXT_TYPES = {"cstr": (ctypes.c_char_p,), "utf8": (ctypes.c_char_p, ctypes.c_size_t)}
_TEXT_TYPES.update((f"literal_{kind}", types) for kind, types in tuple(_TEXT_TYPES.items()))
_FLOAT_KINDS = {"real", "real32", "f32", "f64"}
_BYTE_POINTER = ctypes.POINTER(ctypes.c_uint8)
_BYTE_ANCHOR = ctypes.c_uint8 * 0
_DLL_LOAD_DIR = 0x00000100
_SYSTEM32 = 0x00000800


def _release(handle):
    # CDLL has no public close method. Release the reference acquired by CDLL.
    if sys.platform == "win32":
        from _ctypes import FreeLibrary

        FreeLibrary(handle)
    else:
        from _ctypes import dlclose

        dlclose(handle)


def _open(path):
    try:
        if sys.platform == "win32":
            return ctypes.CDLL(str(path), winmode=_DLL_LOAD_DIR | _SYSTEM32)
        return ctypes.CDLL(str(path), mode=ctypes.RTLD_LOCAL)
    except OSError as error:
        raise ForeignBindingError(f"could not load VM library {str(path)!r}: {error}") from error


def _parameter(kind, ctype, value, label):
    if kind in {"real", "f64"}:
        return ctype.from_buffer_copy(value.to_bytes(8, sys.byteorder, signed=True))
    if kind == "real32":
        return ctype(float64.value(value))
    if kind == "f32":
        if not 0 <= value < 1 << 32:
            raise ForeignBindingError(f"{label} is outside the range of f32 bits")
        return ctype.from_buffer_copy(value.to_bytes(4, sys.byteorder))
    if kind == "bool":
        if value not in (0, 1):
            raise ForeignBindingError(f"{label} is outside the range of bool")
        return bool(value)
    width = ctypes.sizeof(ctype) * 8
    if kind in _SIGNED_PLATFORM_TYPES or kind in {"i8", "i16", "i32", "i64"}:
        limit = 1 << (width - 1)
        if not -limit <= value < limit:
            raise ForeignBindingError(f"{label} is outside the range of {kind}")
        return value
    if width == 64:  # Y stores the high half of a 64-bit unsigned range as negative cells.
        return value & ((1 << width) - 1)
    if not 0 <= value < 1 << width:
        raise ForeignBindingError(f"{label} is outside the range of {kind}")
    return value


def _result(kind, value):
    if kind == "void":
        return 0
    if kind == "real32":
        return int.from_bytes(bytes(_Float64(value.value)), sys.byteorder, signed=True)
    if kind in {"f32", "f64", "real"}:
        return int.from_bytes(bytes(value), sys.byteorder, signed=kind != "f32")
    return int(value) - (1 << 64) if value >= 1 << 63 else int(value)


def _text_parameter(kind, address, count, memory, limit, find_text, label):
    if kind.startswith("literal_") and count == -1:
        text = find_text(address)
        if text is None:
            raise ForeignBindingError(f"{label} has an invalid text handle")
        data = text.utf8
    else:
        if not (0 <= address <= limit and 0 <= count <= limit - address):
            raise ForeignBindingError(f"{label} text slice is outside Y memory")
        try:
            data = "".join(map(chr, memory[address:address + count])).encode("utf-8")
        except (UnicodeError, ValueError, OverflowError) as error:
            raise ForeignBindingError(f"{label} is not valid Unicode text") from error
    c_string = kind.removeprefix("literal_") == "cstr"
    if c_string and b"\0" in data:
        raise ForeignBindingError(f"{label} contains a NUL byte in a C string")
    try:
        copied = ctypes.create_string_buffer(data)
    except (MemoryError, OverflowError) as error:
        raise ForeignBindingError(f"{label} could not be copied to a C text buffer") from error
    return (copied,) if c_string else (copied, len(data))


@dataclass
class _CellTransfer:
    kind: str
    address: int
    count: int
    scalar: bool
    value: object
    initialized: bool = False
    writable: bool = False

    def native_argument(self):
        return ctypes.byref(self.value) if self.scalar else self.value

    def read_cells(self):
        if self.scalar:
            value = self.value if self.kind in _FLOAT_KINDS else self.value.value
            return [_result(self.kind, value)]
        return [_result(self.kind, self.value[index]) for index in range(self.count)]


def _cell_transfer(binding, address, count, memory, limit, transfers, label):
    scalar = isinstance(binding, ForeignReference)
    target = binding.target if scalar else binding.element
    ctype = _TYPES.get(target) if isinstance(target, str) else None
    if scalar and (binding.is_cpp or ctype is None):
        raise ForeignBindingError(f"{label} has an unsupported VM reference type {binding.signature()}")
    if not scalar and (binding.cpp_span or binding.packed or ctype is None):
        raise ForeignBindingError(f"{label} has an unsupported VM buffer type {binding.signature()}")
    if scalar and not 0 <= address < limit:
        raise ForeignBindingError(f"{label} reference is outside Y memory")
    if not scalar and not (0 <= address <= limit and 0 <= count <= limit - address):
        raise ForeignBindingError(f"{label} buffer is outside Y memory")

    key = address, count, target, scalar
    transfer = transfers.get(key)
    if transfer is None:
        for other in transfers.values():
            if not (count and other.count and address < other.address + other.count
                    and other.address < address + count):
                continue
            if scalar and other.scalar:
                raise ForeignBindingError("foreign references to one Y cell must have the same scalar type")
            raise ForeignBindingError("overlapping foreign buffers must share type, address and length")
        transfer = transfers[key] = _CellTransfer(target, address, count, scalar, None)

    storage_type = ctype if scalar else ctype * max(1, count)
    try:
        if binding.reads_initial and not transfer.initialized:
            values = tuple(_parameter(target, ctype, memory[address + index],
                                      label if scalar else f"{label} element {index}")
                           for index in range(count))
            if scalar and isinstance(values[0], ctype):
                transfer.value = values[0]
            else:
                transfer.value = storage_type(*values)
            transfer.initialized = True
        elif transfer.value is None:
            transfer.value = storage_type()
    except (MemoryError, OverflowError) as error:
        raise ForeignBindingError(f"{label} could not allocate foreign storage") from error
    transfer.writable |= not binding.readonly
    return ctypes.POINTER(ctype), transfer


def _packed_parameter(binding, descriptor, memory, limit, byte_span, literals, pins, label):
    if not 0 <= descriptor <= limit - 3:
        raise ForeignBindingError(f"{label} packed span descriptor is outside Y memory")
    handle, offset, count = memory[descriptor:descriptor + 3]
    view = byte_span(handle, offset, count)
    if view is None:
        raise ForeignBindingError(f"{label} packed byte span is unavailable or out of bounds")
    pins.callback(view.release)
    if not binding.readonly and view.readonly:
        raise ForeignBindingError(f"{label} packed byte span is read-only")

    count_type = _TYPES[binding.count_type]
    native_count = _parameter(binding.count_type, count_type, count, f"{label} length")
    try:
        if view.readonly:
            if handle not in literals:
                source = view.obj
                literals[handle] = (ctypes.c_uint8 * len(source)).from_buffer_copy(source)
            address = ctypes.addressof(literals[handle]) + offset
        else:
            # The memoryview pins the owner until the C call has returned.
            address = ctypes.addressof(_BYTE_ANCHOR.from_buffer(view))
    except (MemoryError, OverflowError) as error:
        raise ForeignBindingError(f"{label} could not borrow packed bytes") from error
    return (_BYTE_POINTER, count_type), (ctypes.cast(address, _BYTE_POINTER), native_count)


class ForeignBindings:
    """One VM invocation owns its loaded library references and typed calls."""

    def __init__(self, files):
        self._files = tuple(files)
        self._libraries = {}
        self._functions = {}
        self._resources = ExitStack()

    def close(self):
        self._functions.clear()
        self._libraries.clear()
        self._resources.close()

    def _load(self):
        for file in self._files:
            try:
                path = Path(file).resolve(strict=True)
                if not path.is_file():
                    raise OSError("not a regular file")
            except (OSError, RuntimeError, ValueError) as error:
                raise ForeignBindingError(f"invalid VM library file {str(file)!r}: {error}") from error
            if path not in self._libraries:
                library = self._libraries[path] = _open(path)
                self._resources.callback(_release, library._handle)

    def _resolve(self, symbol, signature):
        if symbol in self._functions:
            previous, function = self._functions[symbol]
            if previous != signature:
                raise ForeignBindingError(f"conflicting C signatures for VM foreign function {symbol!r}")
            return function
        if not self._libraries:
            self._load()
        matches = {}
        for path, library in self._libraries.items():
            try:
                function = library[symbol]
            except AttributeError:
                continue
            # Multiple handles can find the same function through a shared dependency.
            address = ctypes.cast(function, ctypes.c_void_p).value
            matches.setdefault(address, (path, function))
        if not matches:
            searched = ", ".join(str(path) for path in self._libraries)
            raise ForeignBindingError(f"VM foreign symbol {symbol!r} not found in configured libraries: {searched}")
        if len(matches) > 1:
            searched = ", ".join(str(path) for path, _ in matches.values())
            raise ForeignBindingError(f"VM foreign symbol {symbol!r} found in multiple configured libraries: {searched}")
        _, function = next(iter(matches.values()))
        function.restype, function.argtypes = signature
        self._functions[symbol] = signature, function
        return function

    def call(self, call, memory, frame, limit, find_text, byte_span=None):
        with ExitStack() as pins:
            return self._call(call, memory, frame, limit, find_text, byte_span, pins)

    def _call(self, call, memory, frame, limit, find_text, byte_span, pins):
        label = f"VM foreign function {call.symbol!r}"
        if call.language != "c" or call.operation or call.variadic_start is not None:
            raise ForeignBindingError(f"{label} requires a fixed-arity extern c function for VM execution")
        if call.result not in _TYPES:
            raise ForeignBindingError(f"{label} has an unsupported VM ABI type {call.result!s}")
        if not 0 <= frame <= limit - call.arity:
            raise ForeignBindingError(f"{label} arguments are outside the Y stack frame")
        parameter_types = []
        operands = []
        transfers = {}
        literals = {}
        for index, (slot, kind) in enumerate(call.parameter_slots(), 1):
            argument = f"{label} argument {index}"
            position = frame + slot
            if isinstance(kind, ForeignReference):
                parameter, reference = _cell_transfer(kind, memory[position], 1, memory, limit, transfers, argument)
                parameter_types.append(parameter)
                operands.append(reference)
            elif isinstance(kind, ForeignBuffer) and kind.packed:
                types, values = _packed_parameter(kind, memory[position], memory, limit, byte_span,
                                                  literals, pins, argument)
                parameter_types.extend(types)
                operands.extend(values)
            elif isinstance(kind, ForeignBuffer):
                count = memory[position + 1]
                count_ctype = _TYPES[kind.count_type]
                native_count = _parameter(kind.count_type, count_ctype, count, f"{argument} length")
                parameter, buffer = _cell_transfer(kind, memory[position], count, memory, limit, transfers, argument)
                parameter_types.extend((parameter, count_ctype))
                operands.extend((buffer, native_count))
            elif kind in _TEXT_TYPES:
                parameter_types.extend(_TEXT_TYPES[kind])
                operands.extend(_text_parameter(kind, memory[position], memory[position + 1],
                                                memory, limit, find_text, argument))
            elif kind in _TYPES:
                ctype = _TYPES[kind]
                parameter_types.append(ctype)
                operands.append(_parameter(kind, ctype, memory[position], argument))
            else:
                raise ForeignBindingError(f"{label} has an unsupported VM ABI type {kind!s}")
        function = self._resolve(call.symbol, (_TYPES[call.result], tuple(parameter_types)))
        arguments = [value.native_argument() if isinstance(value, _CellTransfer) else value for value in operands]
        try:
            result = _result(call.result, function(*arguments))
        except (ctypes.ArgumentError, OSError) as error:
            raise ForeignBindingError(f"{label} could not be called: {error}") from error
        updated = [(transfer.address, transfer.read_cells()) for transfer in transfers.values() if transfer.writable]
        for address, values in updated:
            memory[address:address + len(values)] = values
        return result
