
#ifndef MANUAL_CALLBACK_H
#define MANUAL_CALLBACK_H
#include <stdint.h>

static inline int32_t apply_two(
    int32_t (*transform)(int32_t), int32_t value
) {
    int32_t first = transform(value);
    return first + transform(value + 1);
}

#endif
