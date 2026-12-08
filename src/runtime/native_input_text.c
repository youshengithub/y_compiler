#include "native_runtime.h"
#include "native_text.h"

#include <stdlib.h>
#include <string.h>

int64_t y_stdin_read_line_text(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (y_in_worker() || frame < 0 || frame >= Y_MEMORY_SIZE) return -1;
    int64_t limit = memory[frame];
    if (limit < 0 || limit > Y_MAX_BUFFER_BYTES) return -1;
    size_t maximum = (size_t)limit;
    y_flush_stdout();

    unsigned char local[512];
    size_t length = 0, characters = 0, capacity = sizeof local;
    unsigned char *heap = NULL, *data = local;
    int64_t result = 0;
    int point;
    while ((point = y_read_stdin_point()) != -1 && point != '\n') {
        if (point == -3) {
            result = -1;
            break;
        }
        // Input cannot be rewound. Consume the rest of a rejected line.
        if (result < 0) continue;
        if (point == -2) {
            result = -3;
            continue;
        }
        unsigned char encoded[4];
        size_t width = (size_t)y_encode_utf8(point, encoded);
        if (width > maximum - length) {
            result = -2;
            continue;
        }
        if (width > capacity - length) {
            size_t expanded_capacity = capacity * 2;
            if (expanded_capacity > maximum) expanded_capacity = maximum;
            int from_stack = heap == NULL;
            unsigned char *expanded = realloc(heap, expanded_capacity);
            if (!expanded) {
                result = -4;
                continue;
            }
            if (from_stack) memcpy(expanded, local, length);
            data = heap = expanded;
            capacity = expanded_capacity;
        }
        memcpy(data + length, encoded, width);
        length += width;
        ++characters;
    }

    if (!result && (point == '\n' || length)) {
        result = y_owned_text_join((YTextView){data, length, characters}, (YTextView){0});
        if (result < 0) result = -4;
    }
    free(heap);
    return result;
}
