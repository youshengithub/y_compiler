"""Encode explicit floating-point bit constants for Y's integer cells."""

from decimal import Decimal, InvalidOperation


_LAYOUT = {
    32: (23, 127, -46, 38),
    64: (52, 1023, -324, 308),
}


def float_literal_bits(text):
    width = int(text[1:3])
    return decimal_float_bits(text[8:-1], width, label=f"f{width} bit literal")


def decimal_float_bits(text, width=64, *, label="real literal"):
    fraction_width, bias, lowest_decimal, highest_decimal = _LAYOUT[width]
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"invalid {label}") from error
    if not value.is_finite():
        raise ValueError(f"invalid {label}")
    sign = int(value.is_signed()) << (width - 1)
    magnitude = 0
    if value and value.adjusted() >= lowest_decimal:
        if value.adjusted() > highest_decimal:
            raise ValueError(f"{label} overflows")
        numerator, denominator = value.copy_abs().as_integer_ratio()
        exponent = numerator.bit_length() - denominator.bit_length()
        below_power = (numerator < denominator << exponent if exponent >= 0
                       else numerator << -exponent < denominator)
        if below_power:
            exponent -= 1
        exponent = max(exponent, 1 - bias)
        shift = fraction_width - exponent
        if shift >= 0:
            numerator <<= shift
        else:
            denominator <<= -shift
        significand, remainder = divmod(numerator, denominator)
        # Ties round to an even significand, including at the subnormal boundary.
        if 2 * remainder > denominator or (2 * remainder == denominator and significand & 1):
            significand += 1
        unit = 1 << fraction_width
        if significand == 2 * unit:
            significand >>= 1
            exponent += 1
        if exponent > bias:
            raise ValueError(f"{label} overflows")
        if significand >= unit:
            magnitude = ((exponent + bias) << fraction_width) | (significand - unit)
        else:
            magnitude = significand
    bits = sign | magnitude
    return bits - (1 << 64) if width == 64 and sign else bits
