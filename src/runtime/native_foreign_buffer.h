#ifndef Y_NATIVE_FOREIGN_BUFFER_H
#define Y_NATIVE_FOREIGN_BUFFER_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { Y_BYTE_HANDLE, Y_BYTE_START, Y_BYTE_COUNT, Y_BYTE_SPAN_SLOTS };

typedef struct {
    int64_t handle;
    const unsigned char *data;
    size_t size;
} YForeignBytes;

int64_t y_buffer_from_bytes(const unsigned char *data, size_t size);
/* A negative result means the span is valid but read-only. */
int y_borrow_foreign_bytes(const int64_t *span, int writable, YForeignBytes *borrow);
void y_release_foreign_bytes(YForeignBytes *borrows, size_t count);

#ifdef __cplusplus
}
#endif
#endif
