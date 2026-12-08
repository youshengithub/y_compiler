#ifndef Y_NATIVE_FOREIGN_TEXT_H
#define Y_NATIVE_FOREIGN_TEXT_H

#include <stddef.h>
#include <stdint.h>
#include <wchar.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    void *data;
    size_t size;
    int owned;
    int64_t pinned;
} YForeignText;

int y_ffi_borrow_text(int64_t handle, int reject_nul, YForeignText *text);
int64_t y_owned_text_from_utf8(const char *data, size_t size);
int y_ffi_encode_text(const int64_t *points, size_t count, int reject_nul, YForeignText *text);
int64_t y_ffi_decode_text(const char *text, size_t size, int64_t *output, size_t capacity);
int y_ffi_encode_wide(const int64_t *points, size_t count, int reject_nul, YForeignText *text);
int64_t y_ffi_decode_wide(const wchar_t *text, size_t size, int64_t *output, size_t capacity);
int y_ffi_encode_utf16(const int64_t *points, size_t count, int reject_nul, YForeignText *text);
int y_ffi_encode_utf32(const int64_t *points, size_t count, int reject_nul, YForeignText *text);
int64_t y_ffi_decode_utf16(const void *text, size_t size, int64_t *output, size_t capacity);
int64_t y_ffi_decode_utf32(const void *text, size_t size, int64_t *output, size_t capacity);
void y_ffi_release_texts(YForeignText *texts, size_t count);

#ifdef __cplusplus
}
#endif

#endif
