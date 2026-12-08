#include "native_runtime.h"
#include "native_foreign_buffer.h"

#include <stdlib.h>
#include <string.h>

enum {
    BUFFER_OPEN = 1, BUFFER_CLOSE, BUFFER_SIZE, BUFFER_RESIZE, BUFFER_READ, BUFFER_WRITE, BUFFER_APPEND,
    BUFFER_CRC32, BUFFER_APPEND_BUFFER, BUFFER_CRC32_UPDATE,
    BUFFER_READ_CELLS, BUFFER_WRITE_CELLS, BUFFER_APPEND_CELLS, BUFFER_COPY, BUFFER_CLAIM
};

#ifdef YC_DEBUG_BYTE_BUFFERS
_Thread_local YByteBuffer *y_debug_byte_buffers;
const YByteLiteral *y_debug_byte_literals;
size_t y_debug_byte_literal_count;
#define buffers y_debug_byte_buffers
#define byte_literals y_debug_byte_literals
#define byte_literal_count y_debug_byte_literal_count
#else
static _Thread_local YByteBuffer *buffers;
static const YByteLiteral *byte_literals;
static size_t byte_literal_count;
#endif
static _Thread_local int cleanup_registered;

void y_init_byte_literals(const YByteLiteral *literals, size_t count) {
    byte_literals = literals;
    byte_literal_count = count;
}

static const YByteLiteral *find_literal(int64_t handle) {
    size_t first = 0, last = byte_literal_count;
    while (first < last) {
        size_t middle = first + (last - first) / 2;
        const YByteLiteral *literal = byte_literals + middle;
        if (handle == literal->handle) return literal;
        if (handle > literal->handle) last = middle;
        else first = middle + 1;
    }
    return NULL;
}

static YByteBuffer **buffer_slot(int64_t handle) {
    YByteBuffer **entry = &buffers;
    while (*entry && (*entry)->handle != handle) entry = &(*entry)->next;
    return entry;
}

static void free_buffer(YByteBuffer *buffer) {
    free(buffer->data);
    free(buffer);
}

static void remove_buffer(YByteBuffer **slot) {
    YByteBuffer *buffer = *slot;
    *slot = buffer->next;
    free_buffer(buffer);
}

static void cleanup_buffers(void) {
    while (buffers) {
        remove_buffer(&buffers);
    }
}

static int reserve(YByteBuffer *buffer, size_t required) {
    if (required <= buffer->capacity) return 1;
    if (buffer->borrows) return 0;
    size_t capacity = buffer->capacity < 128 ? 256 : buffer->capacity * 2;
    if (capacity > Y_MAX_BUFFER_BYTES) capacity = Y_MAX_BUFFER_BYTES;
    if (capacity < required) capacity = required;
    unsigned char *data = realloc(buffer->data, capacity);
    if (!data) return 0;
    buffer->data = data;
    buffer->capacity = capacity;
    return 1;
}

static int64_t open_buffer(int64_t capacity) {
    if (capacity < 0 || capacity > Y_MAX_BUFFER_BYTES) return -1;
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

int64_t y_buffer_from_bytes(const unsigned char *data, size_t size) {
    if (size > Y_MAX_BUFFER_BYTES || (!data && size)) return -1;
    int64_t handle = open_buffer((int64_t)size);
    if (handle < 0) return -1;
    YByteBuffer *buffer = *buffer_slot(handle);
    if (size) memcpy(buffer->data, data, size);
    buffer->size = size;
    return handle;
}

static int64_t resize_buffer(YByteBuffer *buffer, int64_t count) {
    if (count < 0 || count > Y_MAX_BUFFER_BYTES || !reserve(buffer, (size_t)count)) return -1;
    if ((size_t)count > buffer->size) memset(buffer->data + buffer->size, 0, (size_t)count - buffer->size);
    buffer->size = (size_t)count;
    return 0;
}

static unsigned char *mutable_span(YByteBuffer *buffer, int64_t offset, int64_t count) {
    if (!buffer || buffer->closed || count < 0 || offset < 0 || offset > (int64_t)buffer->size - count) return NULL;
    static unsigned char empty;
    return count ? buffer->data + offset : &empty;
}

const unsigned char *y_buffer_read_span(int64_t handle, int64_t offset, int64_t count) {
    if (handle >= 0) return mutable_span(*buffer_slot(handle), offset, count);
    const YByteLiteral *literal = find_literal(handle);
    if (!literal || count < 0 || offset < 0 || offset > (int64_t)literal->size - count) return NULL;
    return literal->data + offset;
}

const unsigned char *y_buffer_view(const int64_t *memory, int64_t base, size_t *count) {
    if (base < 0 || base > Y_MEMORY_SIZE - Y_BYTE_SPAN_SLOTS) return NULL;
    const int64_t *span = memory + base;
    const unsigned char *data = y_buffer_read_span(span[Y_BYTE_HANDLE], span[Y_BYTE_START], span[Y_BYTE_COUNT]);
    if (data) *count = (size_t)span[Y_BYTE_COUNT];
    return data;
}

unsigned char *y_buffer_write_span(int64_t handle, int64_t offset, int64_t count) {
    return handle >= 0 ? mutable_span(*buffer_slot(handle), offset, count) : NULL;
}

int y_borrow_foreign_bytes(const int64_t *span, int writable, YForeignBytes *borrow) {
    int64_t handle = span[Y_BYTE_HANDLE];
    int64_t count = span[Y_BYTE_COUNT];
    if (handle < 0) {
        const unsigned char *data = y_buffer_read_span(handle, span[Y_BYTE_START], count);
        if (!data) return 0;
        if (writable) return -1;
        *borrow = (YForeignBytes){handle, data, (size_t)count};
        return 1;
    }
    YByteBuffer *buffer = *buffer_slot(handle);
    unsigned char *data = mutable_span(buffer, span[Y_BYTE_START], count);
    if (!data || buffer->borrows == SIZE_MAX) return 0;
    buffer->borrows++;
    *borrow = (YForeignBytes){handle, data, (size_t)count};
    return 1;
}

void y_release_foreign_bytes(YForeignBytes *borrows, size_t count) {
    for (size_t index = 0; index < count; ++index) {
        if (!borrows[index].data) continue;
        if (borrows[index].handle < 0) {
            borrows[index].data = NULL;
            continue;
        }
        YByteBuffer **slot = buffer_slot(borrows[index].handle);
        YByteBuffer *buffer = *slot;
        borrows[index].data = NULL;
        if (buffer && --buffer->borrows == 0 && buffer->closed) remove_buffer(slot);
    }
}

unsigned char *y_buffer_append_span(int64_t handle, int64_t count) {
    YByteBuffer *buffer = *buffer_slot(handle);
    if (!buffer || buffer->closed || count < 0 || count > Y_MAX_BUFFER_BYTES - (int64_t)buffer->size) return NULL;
    if (!reserve(buffer, buffer->size + (size_t)count)) return NULL;
    static unsigned char empty;
    return count ? buffer->data + buffer->size : &empty;
}

void y_buffer_commit_append(int64_t handle, int64_t count) {
    YByteBuffer *buffer = *buffer_slot(handle);
    if (buffer && !buffer->closed && count > 0 && (uint64_t)count <= buffer->capacity - buffer->size)
        buffer->size += (size_t)count;
}

int64_t y_buffer_append_utf8(int64_t handle, YTextView text) {
    if (text.bytes > Y_MAX_BUFFER_BYTES) return -1;
    int64_t count = (int64_t)text.bytes;
    unsigned char *target = y_buffer_append_span(handle, count);
    if (!target) return -1;
    if (count) memcpy(target, text.data, (size_t)count);
    y_buffer_commit_append(handle, count);
    return count;
}

int64_t y_buffer_call(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 5) return -1;
    int64_t operation = memory[frame], handle = memory[frame + 1], offset = memory[frame + 2];
    int64_t address = memory[frame + 3], count = memory[frame + 4];
    if (operation == BUFFER_OPEN) return open_buffer(count);

    if (operation == BUFFER_COPY) {
        if (address < 0 || address > Y_MEMORY_SIZE - 2) return -1;
        const unsigned char *source = y_buffer_read_span(memory[address], memory[address + 1], count);
        unsigned char *destination = y_buffer_write_span(handle, offset, count);
        if (!source || !destination) return -1;
        if (count) memmove(destination, source, (size_t)count);
        return count;
    }
    if (operation == BUFFER_CRC32) {
        const unsigned char *data = y_buffer_read_span(handle, offset, count);
        return data ? (int64_t)y_crc32_packed(data, (size_t)count) : -1;
    }
    if (operation == BUFFER_CRC32_UPDATE) {
        const unsigned char *data = y_buffer_read_span(handle, offset, count);
        if (!data || (uint64_t)address > UINT32_MAX) return -1;
        return (int64_t)y_crc32_update_packed(data, (size_t)count, (uint32_t)address);
    }
    if (handle < 0) {
        const YByteLiteral *literal = find_literal(handle);
        if (!literal) return -1;
        if (operation == BUFFER_SIZE) return (int64_t)literal->size;
        if (operation != BUFFER_READ || count < 0 || address < 0 ||
                address > Y_MEMORY_SIZE - count || offset < 0 || offset > (int64_t)literal->size - count) return -1;
        for (int64_t i = 0; i < count; ++i) memory[address + i] = literal->data[offset + i];
        return count;
    }
    YByteBuffer **entry = buffer_slot(handle);
    YByteBuffer *buffer = *entry;
    if (!buffer || buffer->closed) return -1;
    if (operation == BUFFER_CLAIM) {
        if (buffer->claimed) return -1;
        buffer->claimed = 1;
        return (int64_t)buffer->size;
    }
    if (operation == BUFFER_CLOSE) {
        buffer->closed = 1;
        if (!buffer->borrows) remove_buffer(entry);
        return 0;
    }
    if (operation == BUFFER_SIZE) return (int64_t)buffer->size;
    if (operation == BUFFER_RESIZE) return resize_buffer(buffer, count);
    if (operation == BUFFER_APPEND_BUFFER) {
        YByteBuffer *source = *buffer_slot(address);
        if (!source || source->closed || count < 0 || offset < 0 || offset > (int64_t)source->size - count ||
            count > Y_MAX_BUFFER_BYTES - (int64_t)buffer->size) return -1;
        if (!count) return 0;
        size_t end = buffer->size + (size_t)count;
        if (!reserve(buffer, end)) return -1;
        memcpy(buffer->data + buffer->size, source->data + offset, (size_t)count);
        buffer->size = end;
        return count;
    }
    if (count < 0 || count > Y_MEMORY_SIZE || address < 0 || address > Y_MEMORY_SIZE - count) return -1;
    size_t width = 1;
    if (operation >= BUFFER_READ_CELLS && operation <= BUFFER_APPEND_CELLS) {
        operation -= BUFFER_READ_CELLS - BUFFER_READ;
        width = sizeof(*memory);
        if (buffer->size % width) return -1;
    }
    if (operation < BUFFER_READ || operation > BUFFER_APPEND) return -1;

    int64_t limit = (int64_t)(buffer->size / width);
    if (operation == BUFFER_APPEND) {
        offset = limit;
        limit = Y_MAX_BUFFER_BYTES / (int64_t)width;
    }
    if (offset < 0 || offset > limit - count) return -1;
    if (!count) return 0;

    size_t start = (size_t)offset * width;
    size_t bytes = (size_t)count * width;
    if (operation == BUFFER_READ) {
        if (width == 1) {
            for (int64_t i = 0; i < count; ++i) memory[address + i] = buffer->data[start + i];
        } else {
            memcpy(memory + address, buffer->data + start, bytes);
        }
    } else {
        if (width == 1) {
            for (int64_t i = 0; i < count; ++i)
                if ((uint64_t)memory[address + i] > 255) return -1;
        }
        size_t end = start + bytes;
        if (!reserve(buffer, end)) return -1;
        if (width == 1) {
            for (int64_t i = 0; i < count; ++i) buffer->data[start + i] = (unsigned char)memory[address + i];
        } else {
            memcpy(buffer->data + start, memory + address, bytes);
        }
        if (operation == BUFFER_APPEND) buffer->size = end;
    }
    return count;
}
