#ifndef Y_NATIVE_FLOAT64_H
#define Y_NATIVE_FLOAT64_H

#include "native_runtime.h"

#include <float.h>
#include <math.h>

_Static_assert(sizeof(double) == sizeof(int64_t) && FLT_RADIX == 2
               && DBL_MANT_DIG == 53 && DBL_MAX_EXP == 1024, "Y requires IEEE 754 binary64");
_Static_assert(sizeof(float) == sizeof(uint32_t) && FLT_MANT_DIG == 24 && FLT_MAX_EXP == 128,
               "Y requires IEEE 754 binary32");

#define Y_F64_SIGN UINT64_C(0x8000000000000000)
#define Y_F64_INFINITY UINT64_C(0x7FF0000000000000)
#define Y_F64_NAN INT64_C(0x7FF8000000000000)

static inline uint64_t y_f64_magnitude(int64_t cell) {
    return (uint64_t)cell & ~Y_F64_SIGN;
}

static inline int64_t y_f64_as_cell(uint64_t bits) {
    int64_t cell;
    memcpy(&cell, &bits, sizeof cell);
    return cell;
}

static inline double y_f64_value(int64_t cell) {
    double value;
    memcpy(&value, &cell, sizeof value);
    return value;
}

static inline int64_t y_f64_bits(double value) {
    int64_t cell;
    memcpy(&cell, &value, sizeof cell);
    return y_f64_magnitude(cell) > Y_F64_INFINITY ? Y_F64_NAN : cell;
}

static inline int64_t y_f64_add(int64_t left, int64_t right) {
    return y_f64_bits(y_f64_value(left) + y_f64_value(right));
}

static inline int64_t y_f64_sub(int64_t left, int64_t right) {
    return y_f64_bits(y_f64_value(left) - y_f64_value(right));
}

static inline int64_t y_f64_mul(int64_t left, int64_t right) {
    return y_f64_bits(y_f64_value(left) * y_f64_value(right));
}

static inline int64_t y_f64_div(int64_t left, int64_t right) {
    if (!y_f64_magnitude(right)) {
        uint64_t magnitude = y_f64_magnitude(left);
        if (!magnitude || magnitude > Y_F64_INFINITY) return Y_F64_NAN;
        return y_f64_as_cell(Y_F64_INFINITY | (((uint64_t)left ^ (uint64_t)right) & Y_F64_SIGN));
    }
    return y_f64_bits(y_f64_value(left) / y_f64_value(right));
}

static inline int64_t y_f64_neg(int64_t cell) {
    return y_f64_as_cell((uint64_t)cell ^ Y_F64_SIGN);
}

static inline int64_t y_f64_sqrt(int64_t cell) {
    uint64_t magnitude = y_f64_magnitude(cell);
    if (magnitude > Y_F64_INFINITY || (cell < 0 && magnitude != 0)) return Y_F64_NAN;
    return y_f64_bits(sqrt(y_f64_value(cell)));
}

static inline int64_t y_f64_math_unary(double (*operation)(double), int64_t cell) {
    return y_f64_bits(operation(y_f64_value(cell)));
}

static inline int64_t y_f64_math_binary(double (*operation)(double, double), int64_t left, int64_t right) {
    return y_f64_bits(operation(y_f64_value(left), y_f64_value(right)));
}

static inline int64_t y_f64_from_int(int64_t integer) {
    return y_f64_bits((double)integer);
}

static inline int64_t y_f64_to_int(int64_t cell, int64_t pc) {
    double value = y_f64_value(cell);
    if (!(value >= -9223372036854775808.0 && value < 9223372036854775808.0))
        y_fail(pc, "floating-point value is outside the signed 64-bit integer range");
    return (int64_t)value;
}

static inline int64_t y_f64_to_f32_bits(int64_t cell) {
    uint64_t magnitude = y_f64_magnitude(cell);
    uint32_t sign = cell < 0 ? UINT32_C(0x80000000) : 0;
    if (magnitude > Y_F64_INFINITY) return UINT32_C(0x7FC00000);
    // These binary64 encodings represent the overflow midpoint and the largest binary32 value.
    if (magnitude >= UINT64_C(0x47EFFFFFF0000000)) return sign | UINT32_C(0x7F800000);
    if (magnitude > UINT64_C(0x47EFFFFFE0000000)) return sign | UINT32_C(0x7F7FFFFF);
    float value = (float)y_f64_value(cell);
    uint32_t bits;
    memcpy(&bits, &value, sizeof bits);
    return bits;
}

static inline int64_t y_f64_from_f32_bits(int64_t cell, int64_t pc) {
    if ((uint64_t)cell > UINT32_MAX)
        y_fail(pc, "floating-point bit pattern is outside the unsigned 32-bit range");
    uint32_t bits = (uint32_t)cell;
    if ((bits & UINT32_C(0x7FFFFFFF)) > UINT32_C(0x7F800000)) return Y_F64_NAN;
    float value;
    memcpy(&value, &bits, sizeof value);
    return y_f64_bits((double)value);
}

#endif
