#include "native_runtime.h"
#include "native_text.h"

int64_t y_split_text(YTextView source, YTextView separator, int64_t start, int64_t remainder, int64_t *next) {
    *next = start;
    if (start == -1) return 0;
    if (start < 0 || (uint64_t)start > source.bytes || !separator.bytes) return -2;
    if ((size_t)start < source.bytes && (source.data[start] & 0xc0) == 0x80) return -2;

    YTextView suffix = {start ? source.data + start : source.data, source.bytes - (size_t)start, 0};
    size_t found = remainder ? SIZE_MAX : y_find_text_bytes(suffix, separator);
    size_t length = found == SIZE_MAX ? suffix.bytes : found;
    size_t characters = 0;
    for (size_t offset = 0; offset < length; ++offset) {
        characters += (suffix.data[offset] & 0xc0) != 0x80;
    }
    YTextView part = {suffix.data, length, characters};
    int64_t owner = y_owned_text_join(part, (YTextView){0});
    if (owner > 0) {
        *next = found == SIZE_MAX ? -1 : (int64_t)((size_t)start + found + separator.bytes);
    }
    return owner;
}

int64_t y_split_space(YTextView source, int64_t start, int64_t remainder, int64_t *next) {
    *next = start;
    if (start == -1) return 0;
    if (start < 0 || (uint64_t)start > source.bytes) return -2;

    size_t first = (size_t)start;
    while (first < source.bytes) {
        uint32_t point;
        int width = y_decode_utf8_point(source.data, first, source.bytes, &point);
        if (!width) return -2;
        if (!y_unicode_whitespace(point)) break;
        first += (size_t)width;
    }
    if (first == source.bytes) {
        *next = -1;
        return 0;
    }

    size_t end = first, characters = 0;
    while (end < source.bytes) {
        uint32_t point;
        int width = y_decode_utf8_point(source.data, end, source.bytes, &point);
        if (!width) return -2;
        if (!remainder && y_unicode_whitespace(point)) break;
        end += (size_t)width;
        ++characters;
    }
    YTextView part = {source.data + first, end - first, characters};
    int64_t owner = y_owned_text_join(part, (YTextView){0});
    if (owner > 0) *next = end == source.bytes ? -1 : (int64_t)end;
    return owner;
}

static int line_break(uint32_t point) {
    return point == '\r' || point == '\n' || point == '\v' || point == '\f'
        || (point >= 0x1c && point <= 0x1e) || point == 0x85 || point == 0x2028 || point == 0x2029;
}

int64_t y_split_line(YTextView source, int64_t start, int64_t keepends, int64_t *next) {
    *next = start;
    if (start == -1) return 0;
    if (start < 0 || (uint64_t)start > source.bytes) return -2;
    if ((size_t)start == source.bytes) {
        *next = -1;
        return 0;
    }

    size_t first = (size_t)start;
    size_t end = first, following = first, characters = 0;
    while (end < source.bytes) {
        uint32_t point;
        int width = y_decode_utf8_point(source.data, end, source.bytes, &point);
        if (!width) return -2;
        following = end + (size_t)width;
        if (line_break(point)) {
            size_t ending_characters = 1;
            if (point == '\r' && following < source.bytes && source.data[following] == '\n') {
                ++following;
                ++ending_characters;
            }
            if (keepends) {
                end = following;
                characters += ending_characters;
            }
            break;
        }
        end = following;
        ++characters;
    }
    YTextView part = {source.data + first, end - first, characters};
    int64_t owner = y_owned_text_join(part, (YTextView){0});
    if (owner > 0) *next = following == source.bytes ? -1 : (int64_t)following;
    return owner;
}
