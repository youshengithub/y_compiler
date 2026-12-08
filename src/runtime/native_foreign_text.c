#include "native_runtime.h"
#include "native_foreign_text.h"
#include "native_text.h"

#include <stdlib.h>
#include <string.h>

int y_ffi_encode_text(const int64_t *points, size_t count, int reject_nul, YForeignText *text) {
    if (count > (SIZE_MAX - 1) / 4) return -2;
    char *data = malloc(count * 4 + 1);
    if (!data) return -2;
    size_t size = 0;
    for (size_t i = 0; i < count; ++i) {
        unsigned char bytes[4];
        int width = y_encode_utf8(points[i], bytes);
        if (!width || (reject_nul && points[i] == 0)) {
            free(data);
            return -1;
        }
        memcpy(data + size, bytes, (size_t)width);
        size += (size_t)width;
    }
    data[size] = 0;
    text->data = data;
    text->owned = 1;
    text->size = size;
    return 1;
}

typedef void (*YStoreUnit)(void *, size_t, uint32_t);

static void store_wide(void *data, size_t index, uint32_t unit) {
    ((wchar_t *)data)[index] = (wchar_t)unit;
}

static void store_utf16(void *data, size_t index, uint32_t unit) {
    ((uint16_t *)data)[index] = (uint16_t)unit;
}

static void store_utf32(void *data, size_t index, uint32_t unit) {
    ((uint32_t *)data)[index] = unit;
}

static int encode_units(const int64_t *points, size_t count, int reject_nul, YForeignText *text,
                        size_t unit_size, YStoreUnit store) {
    const size_t units = unit_size == 2 ? 2 : 1;
    if (count > (SIZE_MAX / unit_size - 1) / units) return -2;
    void *data = malloc((count * units + 1) * unit_size);
    if (!data) return -2;
    size_t size = 0;
    for (size_t i = 0; i < count; ++i) {
        int64_t point = points[i];
        if (!y_unicode_scalar(point) || (reject_nul && point == 0)) {
            free(data);
            return -1;
        }
        if (unit_size == 2 && point > 0xFFFF) {
            point -= 0x10000;
            store(data, size++, (uint32_t)(0xD800 + (point >> 10)));
            store(data, size++, (uint32_t)(0xDC00 + (point & 0x3FF)));
        } else {
            store(data, size++, (uint32_t)point);
        }
    }
    store(data, size, 0);
    text->data = data;
    text->owned = 1;
    text->size = size;
    return 1;
}

int y_ffi_encode_wide(const int64_t *points, size_t count, int reject_nul, YForeignText *text) {
    return encode_units(points, count, reject_nul, text, sizeof(wchar_t), store_wide);
}

int y_ffi_encode_utf16(const int64_t *points, size_t count, int reject_nul, YForeignText *text) {
    return encode_units(points, count, reject_nul, text, sizeof(uint16_t), store_utf16);
}

int y_ffi_encode_utf32(const int64_t *points, size_t count, int reject_nul, YForeignText *text) {
    return encode_units(points, count, reject_nul, text, sizeof(uint32_t), store_utf32);
}

static int decode_utf16_point(const void *text, size_t offset, size_t size, uint32_t *point) {
    const unsigned char *bytes = (const unsigned char *)text + offset * sizeof(uint16_t);
    uint16_t high;
    memcpy(&high, bytes, sizeof(high));
    if (high >= 0xD800 && high <= 0xDBFF) {
        if (size - offset < 2) return 0;
        uint16_t low;
        memcpy(&low, bytes + sizeof(high), sizeof(low));
        if (low < 0xDC00 || low > 0xDFFF) return 0;
        *point = 0x10000 + (((uint32_t)high - 0xD800) << 10) + ((uint32_t)low - 0xDC00);
        return 2;
    }
    if (!y_unicode_scalar(high)) return 0;
    *point = high;
    return 1;
}

static int decode_utf32_point(const void *text, size_t offset, size_t size, uint32_t *point) {
    (void)size;
    uint32_t value;
    memcpy(&value, (const unsigned char *)text + offset * sizeof(value), sizeof(value));
    if (!y_unicode_scalar(value)) return 0;
    *point = value;
    return 1;
}

static int decode_wide_point(const void *text, size_t offset, size_t size, uint32_t *point) {
    if (sizeof(wchar_t) == 2) return decode_utf16_point(text, offset, size, point);
    const wchar_t *units = text;
    uint32_t value = (uint32_t)units[offset];
    if (!y_unicode_scalar(value)) return 0;
    *point = value;
    return 1;
}

typedef int (*YDecodePoint)(const void *, size_t, size_t, uint32_t *);

static int64_t decode_text(const void *text, size_t size, int64_t *output, size_t capacity,
                           YDecodePoint decode_point) {
    if (!text) return -1;
    if (!size) return 0;
    if (!capacity) return -2;
    size_t slots = size < capacity ? size : capacity;
    if (slots > SIZE_MAX / sizeof(int64_t)) return -3;
    int64_t *decoded = malloc(slots * sizeof(*decoded));
    if (!decoded) return -3;
    size_t count = 0, offset = 0;
    int64_t status = 0;
    while (offset < size) {
        uint32_t point;
        int width = decode_point(text, offset, size, &point);
        if (!width) { status = -1; break; }
        if (count == slots) { status = -2; break; }
        decoded[count++] = point;
        offset += (size_t)width;
    }
    if (status == 0) {
        memcpy(output, decoded, count * sizeof(*decoded));
        status = (int64_t)count;
    }
    free(decoded);
    return status;
}

int64_t y_ffi_decode_text(const char *text, size_t size, int64_t *output, size_t capacity) {
    return decode_text(text, size, output, capacity, y_decode_utf8_point);
}

int64_t y_ffi_decode_wide(const wchar_t *text, size_t size, int64_t *output, size_t capacity) {
    return decode_text(text, size, output, capacity, decode_wide_point);
}

int64_t y_ffi_decode_utf16(const void *text, size_t size, int64_t *output, size_t capacity) {
    return decode_text(text, size, output, capacity, decode_utf16_point);
}

int64_t y_ffi_decode_utf32(const void *text, size_t size, int64_t *output, size_t capacity) {
    return decode_text(text, size, output, capacity, decode_utf32_point);
}

void y_ffi_release_texts(YForeignText *texts, size_t count) {
    for (size_t i = 0; i < count; ++i) {
        if (texts[i].owned) free(texts[i].data);
        if (texts[i].pinned) y_owned_text_unpin(texts[i].pinned);
        texts[i] = (YForeignText){0};
    }
}
