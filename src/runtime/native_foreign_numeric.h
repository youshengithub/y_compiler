#ifndef Y_NATIVE_FOREIGN_NUMERIC_H
#define Y_NATIVE_FOREIGN_NUMERIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

float y_float32_from_cell(int64_t bits);
int64_t y_float32_to_cell(float value);

#ifdef __cplusplus
}
#endif

#endif
