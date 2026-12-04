#include "native_runtime.h"

#include <stdlib.h>
#include <string.h>

enum {
    BUFFER_OPEN = 1, BUFFER_CLOSE, BUFFER_SIZE, BUFFER_RESIZE, BUFFER_READ, BUFFER_WRITE, BUFFER_APPEND,
    BUFFER_CRC32, BUFFER_APPEND_BUFFER, BUFFER_CRC32_UPDATE
};
enum { MAX_BUFFER_BYTES = 256 * 1024 * 1024 };

typedef struct YByteBuffer {
    int64_t handle;
    size_t size;
    size_t capacity;
    unsigned char *data;
    struct YByteBuffer *next;
} YByteBuffer;

static _Thread_local YByteBuffer *buffers;
static _Thread_local int cleanup_registered;

static YByteBuffer **buffer_slot(int64_t handle) {
    YByteBuffer **entry = &buffers;
    while (*entry && (*entry)->handle != handle) entry = &(*entry)->next;
    return entry;
}

static void free_buffer(YByteBuffer *buffer) {
    free(buffer->data);
    free(buffer);
}

static void cleanup_buffers(void) {
    while (buffers) {
        YByteBuffer *buffer = buffers;
        buffers = buffer->next;
        free_buffer(buffer);
    }
}

static int reserve(YByteBuffer *buffer, size_t required) {
    if (required <= buffer->capacity) return 1;
    size_t capacity = buffer->capacity < 128 ? 256 : buffer->capacity * 2;
    if (capacity > MAX_BUFFER_BYTES) capacity = MAX_BUFFER_BYTES;
    if (capacity < required) capacity = required;
    unsigned char *data = realloc(buffer->data, capacity);
    if (!data) return 0;
    buffer->data = data;
    buffer->capacity = capacity;
    return 1;
}

static int64_t open_buffer(int64_t capacity) {
    if (capacity < 0 || capacity > MAX_BUFFER_BYTES) return -1;
    if (!cleanup_registered) {
        int registered = y_in_worker() ? y_register_worker_cleanup(cleanup_buffers)
                                       : atexit(cleanup_buffers) == 0;
        if (!registered) return -1;
        cleanup_registered = 1;
    }
    YByteBuffer *buffer = calloc(1, sizeof *buffer);
    if (!buffer) return -1;
    if (capacity) {
        buffer->data = malloc((size_t)capacity);
        if (!buffer->data) {
            free_buffer(buffer);
            return -1;
        }
        buffer->capacity = (size_t)capacity;
    }
    buffer->handle = y_allocate_host_handle(0);
    if (buffer->handle < 0) {
        free_buffer(buffer);
        return -1;
    }
    buffer->next = buffers;
    buffers = buffer;
    return buffer->handle;
}

static int64_t resize_buffer(YByteBuffer *buffer, int64_t count) {
    if (count < 0 || count > MAX_BUFFER_BYTES || !reserve(buffer, (size_t)count)) return -1;
    if ((size_t)count > buffer->size) memset(buffer->data + buffer->size, 0, (size_t)count - buffer->size);
    buffer->size = (size_t)count;
    return 0;
}

unsigned char *y_buffer_read_span(int64_t handle, int64_t offset, int64_t count) {
    YByteBuffer *buffer = *buffer_slot(handle);
    if (!buffer || count < 0 || offset < 0 || offset > (int64_t)buffer->size - count) return NULL;
    static unsigned char empty;
    return count ? buffer->data + offset : &empty;
}

unsigned char *y_buffer_append_span(int64_t handle, int64_t count) {
    YByteBuffer *buffer = *buffer_slot(handle);
    if (!buffer || count < 0 || count > MAX_BUFFER_BYTES - (int64_t)buffer->size) return NULL;
    if (!reserve(buffer, buffer->size + (size_t)count)) return NULL;
    static unsigned char empty;
    return count ? buffer->data + buffer->size : &empty;
}

void y_buffer_commit_append(int64_t handle, int64_t count) {
    YByteBuffer *buffer = *buffer_slot(handle);
    if (buffer && count > 0 && (uint64_t)count <= buffer->capacity - buffer->size)
        buffer->size += (size_t)count;
}

int64_t y_buffer_call(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 5) return -1;
    int64_t operation = memory[frame], handle = memory[frame + 1], offset = memory[frame + 2];
    int64_t address = memory[frame + 3], count = memory[frame + 4];
    if (operation == BUFFER_OPEN) return open_buffer(count);

    if (operation == BUFFER_CRC32) {
        const unsigned char *data = y_buffer_read_span(handle, offset, count);
        return data ? (int64_t)y_crc32_packed(data, (size_t)count) : -1;
    }
    if (operation == BUFFER_CRC32_UPDATE) {
        const unsigned char *data = y_buffer_read_span(handle, offset, count);
        if (!data || (uint64_t)address > UINT32_MAX) return -1;
        return (int64_t)y_crc32_update_packed(data, (size_t)count, (uint32_t)address);
    }
    YByteBuffer **entry = buffer_slot(handle);
    YByteBuffer *buffer = *entry;
    if (!buffer) return -1;
    if (operation == BUFFER_CLOSE) {
        *entry = buffer->next;
        free_buffer(buffer);
        return 0;
    }
    if (operation == BUFFER_SIZE) return (int64_t)buffer->size;
    if (operation == BUFFER_RESIZE) return resize_buffer(buffer, count);
    if (operation == BUFFER_APPEND_BUFFER) {
        YByteBuffer *source = *buffer_slot(address);
        if (!source || count < 0 || offset < 0 || offset > (int64_t)source->size - count ||
            count > MAX_BUFFER_BYTES - (int64_t)buffer->size) return -1;
        if (!count) return 0;
        size_t end = buffer->size + (size_t)count;
        if (!reserve(buffer, end)) return -1;
        memcpy(buffer->data + buffer->size, source->data + offset, (size_t)count);
        buffer->size = end;
        return count;
    }
    if (operation < BUFFER_READ || operation > BUFFER_APPEND) return -1;
    if (count < 0 || count > Y_MEMORY_SIZE || address < 0 || address > Y_MEMORY_SIZE - count) return -1;

    int64_t limit = (int64_t)buffer->size;
    if (operation == BUFFER_APPEND) {
        offset = limit;
        limit = MAX_BUFFER_BYTES;
    }
    if (offset < 0 || offset > limit - count) return -1;
    if (operation == BUFFER_READ) {
        for (int64_t i = 0; i < count; ++i) memory[address + i] = buffer->data[offset + i];
    } else {
        for (int64_t i = 0; i < count; ++i)
            if ((uint64_t)memory[address + i] > 255) return -1;
        size_t end = (size_t)(offset + count);
        if (!reserve(buffer, end)) return -1;
        for (int64_t i = 0; i < count; ++i) buffer->data[offset + i] = (unsigned char)memory[address + i];
        if (operation == BUFFER_APPEND) buffer->size = end;
    }
    return count;
}
