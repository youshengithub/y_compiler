#include "native_text_format.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static int append(YTextFormatOutput *output, YTextView part) {
    if (part.bytes > output->capacity - output->bytes) return -1;
    if (output->write && part.bytes && !output->write(output->context, output->bytes, part)) return -5;
    output->bytes += part.bytes;
    output->characters += part.characters;
    return 0;
}

static int append_value(YTextFormatOutput *output, const int64_t *value, YTextResolver resolve) {
    YTextView view;
    char number[32];
    int length;
    switch (value[0]) {
    case 't':
        if (!resolve(value[1], &view)) return -4;
        return append(output, view);
    case 'i':
        length = snprintf(number, sizeof number, "%" PRId64, value[1]);
        break;
    case 'r':
        length = y_format_float64(number, value[1], 17);
        break;
    case 'b':
        view = value[1] ? (YTextView){(const unsigned char *)"true", 4, 4}
                        : (YTextView){(const unsigned char *)"false", 5, 5};
        return append(output, view);
    default:
        return -4;
    }
    if (length < 0 || (size_t)length >= sizeof number) return -4;
    view = (YTextView){(const unsigned char *)number, (size_t)length, (size_t)length};
    return append(output, view);
}

int y_render_text_format(YTextView pattern, const int64_t *values, size_t count, YTextResolver resolve,
                         YTextFormatOutput *output) {
    size_t cursor = 0, field = 0;
    while (cursor < pattern.bytes) {
        size_t start = cursor, characters = 0;
        while (cursor < pattern.bytes && pattern.data[cursor] != '{' && pattern.data[cursor] != '}') {
            characters += (pattern.data[cursor++] & 0xc0) != 0x80;
        }
        int result = append(output, (YTextView){pattern.data + start, cursor - start, characters});
        if (result) return result;
        if (cursor == pattern.bytes) break;
        if (pattern.bytes - cursor < 2) return -2;
        unsigned char first = pattern.data[cursor], second = pattern.data[cursor + 1];
        if (first == second) {
            result = append(output, (YTextView){pattern.data + cursor, 1, 1});
        } else if (first == '{' && second == '}') {
            if (field == count) return -3;
            result = append_value(output, values + 2 * field++, resolve);
        } else {
            return -2;
        }
        if (result) return result;
        cursor += 2;
    }
    return field == count ? 0 : -3;
}

typedef struct {
    unsigned char buffer[512];
    size_t size;
} FormatStream;

static int flush_format_stream(FormatStream *stream) {
    if (!stream->size) return 1;
    int written = y_stdout_write_part(stream->buffer, stream->size);
    stream->size = 0;
    return written;
}

static int print_format_part(void *context, size_t offset, YTextView part) {
    (void)offset;
    FormatStream *stream = context;
    if (part.bytes > sizeof stream->buffer - stream->size && !flush_format_stream(stream)) return 0;
    if (part.bytes > sizeof stream->buffer) return y_stdout_write_part(part.data, part.bytes);
    memcpy(stream->buffer + stream->size, part.data, part.bytes);
    stream->size += part.bytes;
    return 1;
}

int64_t y_print_text_format(YTextView pattern, const int64_t *values, size_t count, YTextResolver resolve, int64_t pc) {
    YTextFormatOutput measured = {NULL, NULL, 0, 0, SIZE_MAX};
    int result = y_render_text_format(pattern, values, count, resolve, &measured);
    if (result) return result;
    if (!measured.bytes) return 0;
    FormatStream stream = {.size = 0};
    YTextFormatOutput output = {print_format_part, &stream, 0, 0, measured.bytes};
    y_lock_stdout();
    result = y_render_text_format(pattern, values, count, resolve, &output);
    if (!result && !flush_format_stream(&stream)) result = -5;
    if (!y_stdout_finish_parts(pc, result == 0) && !result) result = -5;
    y_unlock_stdout();
    return result;
}
