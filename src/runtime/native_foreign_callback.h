#ifndef Y_NATIVE_FOREIGN_CALLBACK_H
#define Y_NATIVE_FOREIGN_CALLBACK_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct YForeignCallbackScope {
    struct YForeignCallbackScope *previous;
    const void *key;
    int64_t *memory;
    int64_t entry;
} YForeignCallbackScope;

void y_ffi_push_callback(YForeignCallbackScope *scope, const void *key, int64_t *memory, int64_t entry);
void y_ffi_pop_callbacks(const YForeignCallbackScope *first);
int64_t y_ffi_invoke_callback(const void *key, const int64_t *args, size_t count);
int y_ffi_try_invoke_callback(const void *key, const int64_t *args, size_t count, int64_t *result);
int64_t y_ffi_callback_widen(float value);
float y_ffi_callback_narrow(int64_t bits);
void y_ffi_bad_callback_result(const void *key);
int64_t y_ffi_execute_callback(int64_t *memory, int64_t entry, const int64_t *args, size_t count);

#ifdef __cplusplus
}
#endif

#endif
