#include "native_runtime.h"

#include <limits.h>

int64_t y_packed_socket_call(const int64_t *memory) {
    enum { MAX_CHUNK = 65536 };
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 5) return -1;
    const int64_t *args = memory + frame;
    int64_t operation = args[0], buffer = args[1], socket = args[2], option = args[3], count = args[4];
    if (count < 0 || count > MAX_CHUNK) return -1;
    if (operation == 1) {
        if (option < -1 || option > INT_MAX) return -1;
        unsigned char *data = y_buffer_append_span(buffer, count);
        if (!data) return -1;
        int64_t received = y_tcp_read_packed(socket, data, (int)count, (int)option);
        if (received > 0) y_buffer_commit_append(buffer, received);
        return received;
    }
    if (operation == 2) {
        const unsigned char *data = y_buffer_read_span(buffer, option, count);
        return data ? y_tcp_write_packed(socket, data, (int)count) : -1;
    }
    return -1;
}
