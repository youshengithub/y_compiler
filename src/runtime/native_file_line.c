#include "native_file_stream.h"
#include "native_runtime.h"
#include "native_text.h"

#include <stdlib.h>

static int64_t read_line(FILE *file, size_t maximum) {
    unsigned char local[512];
    unsigned char *heap = NULL, *data = local;
    size_t length = 0, capacity = sizeof local;
    // Keep room to recognize a CRLF terminator at the byte limit.
    size_t limit = maximum + 1;
    int64_t result;
    int byte;
    while ((byte = fgetc(file)) != EOF && byte != '\n') {
        if (length == limit) {
            result = -2;
            goto done;
        }
        if (length == capacity) {
            size_t expanded_capacity = capacity * 2;
            if (expanded_capacity > limit) expanded_capacity = limit;
            int from_stack = heap == NULL;
            unsigned char *expanded = realloc(heap, expanded_capacity);
            if (!expanded) {
                result = -4;
                goto done;
            }
            if (from_stack) memcpy(expanded, local, length);
            data = heap = expanded;
            capacity = expanded_capacity;
        }
        data[length++] = (unsigned char)byte;
    }
    if (byte == EOF && ferror(file)) {
        result = -1;
        goto done;
    }
    if (byte == EOF && length == 0) {
        result = 0;
        goto done;
    }
    if (byte == '\n' && length && data[length - 1] == '\r') --length;
    if (length > maximum) {
        result = -2;
        goto done;
    }

    size_t characters;
    if (!y_count_utf8(data, length, &characters)) {
        result = -3;
        goto done;
    }
    YTextView line = {data, length, characters};
    result = y_owned_text_join(line, (YTextView){0});
    if (result < 0) result = -4;

done:
    free(heap);
    return result;
}

int64_t y_file_read_line_text(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 2) return -1;
    int64_t maximum = memory[frame + 1];
    if (maximum < 0 || maximum > Y_MAX_BUFFER_BYTES) return -1;
    FILE *file = y_file_read_stream(memory[frame]);
    fpos_t start;
    if (!file || fgetpos(file, &start) != 0) return -1;

    int64_t result = read_line(file, (size_t)maximum);
    if (result < 0) {
        clearerr(file);
        if (fsetpos(file, &start) != 0) return -5;
    }
    return result;
}
