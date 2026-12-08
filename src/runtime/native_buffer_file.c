#include "native_runtime.h"

int64_t y_packed_file_call(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 5) return -1;
    const int64_t *args = memory + frame;
    int64_t operation = args[0], buffer = args[1], file = args[2], offset = args[3], count = args[4];
    if (operation == 1) {
        unsigned char *data = y_buffer_append_span(buffer, count);
        if (!data) return -1;
        int64_t received = y_file_read_packed(file, data, (size_t)count);
        if (received > 0) y_buffer_commit_append(buffer, received);
        return received;
    }
    if (operation == 2) {
        const unsigned char *data = y_buffer_read_span(buffer, offset, count);
        if (!data) return -1;
        return y_file_write_packed(file, data, (size_t)count);
    }
    if (operation == 3) {
        unsigned char *data = y_buffer_write_span(buffer, offset, count);
        if (!data) return -1;
        return y_file_read_packed(file, data, (size_t)count);
    }
    return -1;
}
