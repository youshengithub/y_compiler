"""IEEE 754 binary64 operations on Y's signed 64-bit cells."""

from math import isfinite, isnan, sqrt
import math
import re
from struct import Struct

from ..ir import F64_MATH_BINARY, F64_MATH_UNARY, I64_MIN


_DOUBLE = Struct("<d")
_CELL = Struct("<q")
_SINGLE = Struct("<f")
_U32 = Struct("<I")
_SIGN = 1 << 63
_INFINITY = 0x7FF0000000000000
_NAN = 0x7FF8000000000000
_DECIMAL = re.compile(rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_INVALID_SEPARATOR = re.compile(rb"(?<![0-9])_|_(?![0-9])")
_MATH_BINARY = {operation: getattr(math, function) for operation, function in F64_MATH_BINARY.items()}
_MATH_UNARY = {operation: getattr(math, function) for operation, function in F64_MATH_UNARY.items()}


def value(bits):
    return _DOUBLE.unpack(_CELL.pack(bits))[0]


def _bits(number):
    if isnan(number):
        return _NAN
    return _CELL.unpack(_DOUBLE.pack(number))[0]


def parse_decimal(text, *, grouped=False):
    text = text.strip()
    if grouped and b"_" in text:
        if _INVALID_SEPARATOR.search(text):
            return None
        text = text.replace(b"_", b"")
    if _DECIMAL.fullmatch(text) is None:
        return None
    number = float(text)
    return _bits(number) if isfinite(number) else None


def format_decimal(bits, digits=17):
    return format(value(bits), f".{digits}g")


def binary(operation, left_bits, right_bits):
    left, right = value(left_bits), value(right_bits)
    try:
        return _bits(operation(left, right))
    except ZeroDivisionError:
        if left == 0.0 or isnan(left):
            return _NAN
        negative = (left_bits ^ right_bits) & _SIGN
        return _INFINITY - negative


def binary_math(operation, left_bits, right_bits):
    left, right = value(left_bits), value(right_bits)
    try:
        return _bits(_MATH_BINARY[operation](left, right))
    except (OverflowError, ValueError) as error:
        if isinstance(error, OverflowError) or (operation == "FPOW" and left == 0 and right < 0):
            odd_power = operation == "FPOW" and right.is_integer() and int(right) % 2
            return _INFINITY - (_SIGN if left_bits < 0 and odd_power else 0)
        return _NAN


def _unary_math(operation, number):
    try:
        return _bits(_MATH_UNARY[operation](number))
    except OverflowError:
        return _INFINITY
    except ValueError:
        if ((operation in {"FLOG", "FLOG2", "FLOG10"} and number == 0)
                or (operation == "FLOG1P" and number == -1)):
            return _INFINITY - _SIGN
        return _NAN


def unary(operation, bits):
    if operation == "FNEG":
        return bits + _SIGN if bits < 0 else bits - _SIGN
    if operation == "I2F":
        return _bits(float(bits))
    if operation == "F32TOF64":
        if not 0 <= bits <= 0xFFFFFFFF:
            raise ValueError("floating-point bit pattern is outside the unsigned 32-bit range")
        return _bits(_SINGLE.unpack(_U32.pack(bits))[0])
    number = value(bits)
    if operation in _MATH_UNARY:
        return _unary_math(operation, number)
    if operation == "FSQRT":
        return _NAN if number < 0 else _bits(sqrt(number))
    if operation == "F64TOF32":
        if isnan(number):
            return 0x7FC00000
        try:
            return _U32.unpack(_SINGLE.pack(number))[0]
        except OverflowError:
            return 0xFF800000 if bits < 0 else 0x7F800000
    if not isfinite(number) or not I64_MIN <= number < _SIGN:
        raise ValueError("floating-point value is outside the signed 64-bit integer range")
    return int(number)
