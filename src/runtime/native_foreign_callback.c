#include "native_foreign_callback.h"
#include "native_foreign_numeric.h"
#include "native_runtime.h"

static _Thread_local YForeignCallbackScope *active;

void y_ffi_push_callback(YForeignCallbackScope *scope, const void *key, int64_t *memory, int64_t entry) {
    *scope = (YForeignCallbackScope){active, key, memory, entry};
    active = scope;
}

void y_ffi_pop_callbacks(const YForeignCallbackScope *first) {
    active = first->previous;
}

static const YForeignCallbackScope *find_callback(const void *key) {
    for (const YForeignCallbackScope *scope = active; scope; scope = scope->previous) {
        if (scope->key == key) return scope;
    }
    return NULL;
}

int64_t y_ffi_invoke_callback(const void *key, const int64_t *args, size_t count) {
    int64_t result = 0;
    y_ffi_try_invoke_callback(key, args, count, &result);
    return result;
}

int y_ffi_try_invoke_callback(const void *key, const int64_t *args, size_t count, int64_t *result) {
    const YForeignCallbackScope *scope = find_callback(key);
    if (!scope) return 0;
    *result = y_ffi_execute_callback(scope->memory, scope->entry, args, count);
    return 1;
}

int64_t y_ffi_callback_widen(float value) {
    return y_float32_to_cell(value);
}

float y_ffi_callback_narrow(int64_t bits) {
    return y_float32_from_cell(bits);
}

void y_ffi_bad_callback_result(const void *key) {
    const YForeignCallbackScope *scope = find_callback(key);
    y_fail(scope ? scope->memory[Y_EIP] : 0, "foreign callback return value is out of range");
}
