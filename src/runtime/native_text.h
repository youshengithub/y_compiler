#ifndef Y_NATIVE_TEXT_H
#define Y_NATIVE_TEXT_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#ifdef _WIN32
typedef wchar_t YHostChar;
#define Y_HOST_TEXT_UNITS 2
#else
typedef char YHostChar;
#define Y_HOST_TEXT_UNITS 4
#endif

int64_t y_copy_host_text(const YHostChar *value);

static inline int y_unicode_scalar(int64_t point) {
    return point >= 0 && point <= 0x10FFFF && (point < 0xD800 || point > 0xDFFF);
}

static inline int y_unicode_whitespace(uint32_t point) {
    // Unicode White_Space property.
    return (point >= 0x09 && point <= 0x0d) || point == 0x20 || point == 0x85 || point == 0xa0 ||
           point == 0x1680 || (point >= 0x2000 && point <= 0x200a) || point == 0x2028 ||
           point == 0x2029 || point == 0x202f || point == 0x205f || point == 0x3000;
}

static inline int y_encode_utf8(int64_t point, unsigned char bytes[4]) {
    if (!y_unicode_scalar(point)) return 0;
    if (point < 0x80) {
        bytes[0] = (unsigned char)point;
        return 1;
    }
    static const unsigned char prefix[] = {0, 0, 0xC0, 0xE0, 0xF0};
    int count = point < 0x800 ? 2 : point < 0x10000 ? 3 : 4;
    for (int i = count - 1; i > 0; --i) {
        bytes[i] = (unsigned char)(0x80 | (point & 0x3F));
        point >>= 6;
    }
    bytes[0] = (unsigned char)(prefix[count] | point);
    return count;
}

static inline int y_decode_utf8_point(const void *text, size_t offset, size_t size, uint32_t *point) {
    if (offset >= size) return 0;
    const unsigned char *bytes = (const unsigned char *)text + offset;
    unsigned first = bytes[0];
    if (first < 0x80) {
        *point = first;
        return 1;
    }
    int width;
    uint32_t value, minimum;
    if (first >= 0xC2 && first <= 0xDF) {
        width = 2; value = first & 0x1F; minimum = 0x80;
    } else if (first >= 0xE0 && first <= 0xEF) {
        width = 3; value = first & 0x0F; minimum = 0x800;
    } else if (first >= 0xF0 && first <= 0xF4) {
        width = 4; value = first & 0x07; minimum = 0x10000;
    } else {
        return 0;
    }
    if ((size_t)width > size - offset) return 0;
    for (int i = 1; i < width; ++i) {
        if ((bytes[i] & 0xC0) != 0x80) return 0;
        value = (value << 6) | (bytes[i] & 0x3F);
    }
    if (value < minimum || !y_unicode_scalar(value)) return 0;
    *point = value;
    return width;
}

static inline int y_count_utf8(const void *data, size_t size, size_t *characters) {
    size_t count = 0;
    for (size_t offset = 0; offset < size; ++count) {
        uint32_t point;
        int width = y_decode_utf8_point(data, offset, size, &point);
        if (!width) return 0;
        offset += (size_t)width;
    }
    *characters = count;
    return 1;
}

static inline int64_t y_read_utf8_with_recovery(FILE *file, int restore_invalid_tail) {
    int first = fgetc(file);
    if (first == EOF) return ferror(file) ? -3 : -1;
    if (first < 0x80) return first;
    uint32_t point, minimum;
    int more;
    if (first >= 0xC2 && first <= 0xDF) {
        more = 1; minimum = 0x80; point = first & 0x1F;
    } else if (first >= 0xE0 && first <= 0xEF) {
        more = 2; minimum = 0x800; point = first & 0x0F;
    } else if (first >= 0xF0 && first <= 0xF4) {
        more = 3; minimum = 0x10000; point = first & 0x07;
    } else {
        return -2;
    }
    for (int i = 0; i < more; ++i) {
        int next = fgetc(file);
        if (next == EOF && ferror(file)) return -3;
        if (next < 0x80 || next > 0xBF) {
            if (restore_invalid_tail && next != EOF && ungetc(next, file) == EOF) return -3;
            return -2;
        }
        point = (point << 6) | (next & 0x3F);
    }
    if (point < minimum || !y_unicode_scalar(point))
        return -2;
    return point;
}

static inline int64_t y_read_utf8(FILE *file) {
    return y_read_utf8_with_recovery(file, 0);
}

static inline int32_t y_decode_scalar(const YHostChar **cursor) {
    const YHostChar *text = *cursor;
#ifdef _WIN32
    uint32_t point = *text++;
    if (point >= 0xD800 && point <= 0xDBFF) {
        uint32_t low = *text++;
        if (low < 0xDC00 || low > 0xDFFF) return -1;
        point = 0x10000 + ((point - 0xD800) << 10) + (low - 0xDC00);
    }
#else
    uint32_t point = (unsigned char)*text++;
    if (point >= 0x80) {
        int extra;
        uint32_t minimum;
        if (point >= 0xC2 && point <= 0xDF) {
            extra = 1; minimum = 0x80; point &= 0x1F;
        } else if (point >= 0xE0 && point <= 0xEF) {
            extra = 2; minimum = 0x800; point &= 0x0F;
        } else if (point >= 0xF0 && point <= 0xF4) {
            extra = 3; minimum = 0x10000; point &= 0x07;
        } else {
            return -1;
        }
        for (int i = 0; i < extra; ++i) {
            unsigned char byte = (unsigned char)*text++;
            if (byte < 0x80 || byte > 0xBF) return -1;
            point = (point << 6) | (byte & 0x3F);
        }
        if (point < minimum) return -1;
    }
#endif
    if (!y_unicode_scalar(point)) return -1;
    *cursor = text;
    return (int32_t)point;
}

static inline int64_t y_store_text(const YHostChar *value, int64_t *memory, int64_t capacity) {
    const YHostChar *cursor = value;
    int64_t size = 0;
    int32_t point;
    while ((point = y_decode_scalar(&cursor)) > 0) ++size;
    if (point < 0) return -1;
    if (size >= capacity) return -2;
    cursor = value;
    for (int64_t i = 0; i < size; ++i) memory[i] = y_decode_scalar(&cursor);
    memory[size] = 0;
    return size;
}

#endif
