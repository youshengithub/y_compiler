#ifndef YC_EXAMPLE_NATIVE_C_CALLBACK_H
#define YC_EXAMPLE_NATIVE_C_CALLBACK_H

#include <stdint.h>

static inline int32_t apply_twice(int32_t (*transform)(int32_t), int32_t value) {
    int32_t first = transform(value);
    return first + transform(value + 1);
}

#endif
