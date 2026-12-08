#ifndef Y_NATIVE_RUNTIME_H
#define Y_NATIVE_RUNTIME_H

#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#if defined(_MSC_VER) && !defined(__clang__)
#include <intrin.h>
#endif

enum { Y_EAX = -1, Y_EBX = -2, Y_EBP = -3, Y_ESP = -4, Y_EIP = -5,
       Y_EFG = -6, Y_ETP = -7, Y_MEMORY_SIZE = 100000 };
enum { Y_MAX_BUFFER_BYTES = 256 * 1024 * 1024 };

typedef struct {
    int64_t pc;
    int line;
    const char *path;
} YSourceLocation;

typedef struct {
    const unsigned char *data;
    size_t bytes;
    size_t characters;
} YTextView;

typedef int (*YTextResolver)(int64_t value, YTextView *view);

typedef struct YOwnedText {
    int64_t handle;
    YTextView view;
    struct YOwnedText *next;
    int claimed;
    size_t pins;
    int closed;
    int scoped;
    int64_t previous_in_scope;
#ifdef YC_DEBUG_OWNED_TEXT
    struct YOwnedText *previous;
    struct YOwnedText *bucket_next;
#endif
} YOwnedText;

#ifdef YC_DEBUG_OWNED_TEXT
extern _Thread_local YOwnedText *y_debug_owned_texts;
#endif

int64_t y_owned_text_decimal(int64_t value);
int64_t y_owned_text_join(YTextView left, YTextView right);
int64_t y_owned_text_repeat(YTextView text, int64_t count);
int64_t y_alloc_owned_text(size_t bytes, size_t characters, unsigned char **destination);
int64_t y_owned_text_slice(YTextView text, int64_t start, int64_t count);
int64_t y_owned_text_stride(YTextView text, int64_t start, int64_t stop, int64_t step, int64_t omitted);
int64_t y_owned_text_trim(YTextView text);
int64_t y_owned_text_strip(YTextView text, int64_t edges, const YTextView *mask);
int64_t y_split_text(YTextView source, YTextView separator, int64_t start, int64_t remainder, int64_t *next);
int64_t y_split_space(YTextView source, int64_t start, int64_t remainder, int64_t *next);
int64_t y_split_line(YTextView source, int64_t start, int64_t keepends, int64_t *next);
int64_t y_replace_text(YTextView source, YTextView old, YTextView replacement, int64_t limit);
size_t y_find_text_bytes(YTextView source, YTextView needle);
int64_t y_find_text(YTextView source, YTextView needle);
int64_t y_rfind_text(YTextView source, YTextView needle);
int64_t y_count_text(YTextView source, YTextView needle);
int y_owned_text_claim(int64_t owner);
int y_owned_text_view(int64_t owner, YTextView *text);
int y_owned_text_pin(int64_t owner, YTextView *text);
void y_owned_text_unpin(int64_t owner);
void y_owned_text_close(int64_t owner);
int y_owned_text_hold(int64_t *scope, int64_t owner);
void y_owned_text_drop(int64_t *scope);

_Noreturn void y_fail(int64_t pc, const char *message);
_Noreturn void y_fail_assert(int64_t pc, YTextView message);
_Noreturn void y_fail_foreign(const int64_t *memory, int64_t pc, const char *message);
_Noreturn void y_fail_foreign_at(int64_t pc, int64_t caller, const char *message);
_Noreturn void y_fail_index(int64_t pc, int64_t index, int64_t size);
void y_io_init(void);
void y_init_source_locations(const YSourceLocation *locations, size_t count);
int64_t y_terminal_call(const int64_t *memory);
int64_t y_array_move(int64_t *memory);
int64_t y_array_copy_bytes(int64_t *memory);
int64_t y_crc32_update(const int64_t *memory);
int64_t y_parse_real(int64_t *memory);
int64_t y_parse_real_text(int64_t *memory, YTextResolver resolve);
int64_t y_format_real(int64_t *memory);
int y_format_float64(char text[32], int64_t cell, int digits);
int64_t y_text_length(const int64_t *memory);
void y_array_slice(int64_t *memory, int64_t base, int64_t length,
                   int64_t start, int64_t count, int64_t width, int64_t pc);
uint32_t y_crc32_packed(const unsigned char *bytes, size_t count);
uint32_t y_crc32_update_packed(const unsigned char *bytes, size_t count, uint32_t state);
void y_flush_stdout(void);
int y_finish(uint8_t status);
int64_t y_read(int64_t pc);
int y_read_stdin_point(void);
int64_t y_terminal_read_line(int64_t *memory, int64_t pc);
int64_t y_terminal_read_int(int64_t *memory, int64_t pc);
int64_t y_terminal_write_text(const int64_t *memory, int64_t pc);
void y_write(int64_t value, int64_t pc);
void y_write_utf8(const unsigned char *data, size_t length, int64_t pc);
void y_lock_stdout(void);
void y_unlock_stdout(void);
int y_stdout_write_part(const unsigned char *data, size_t length);
int y_stdout_finish_parts(int64_t pc, int success);
void y_write_error_utf8(const unsigned char *data, size_t length, int64_t pc);
void y_write_number(int64_t value, int64_t pc);
void y_write_float64(int64_t value, int64_t pc);
void y_write_error(int64_t value, int64_t pc);
void y_write_error_number(int64_t value, int64_t pc);
int64_t y_system_call(int64_t *memory, int64_t service);
int64_t y_network_call(int64_t *memory, int64_t service);
void y_gui_init(const char *executable, const char *script);
int64_t y_gui_call(int64_t *memory, int64_t service);
int64_t y_desktop_call(int64_t *memory);
int64_t y_buffer_call(int64_t *memory);
int64_t y_packed_file_call(const int64_t *memory);
int64_t y_packed_socket_call(const int64_t *memory);
typedef struct {
    int64_t handle;
    const unsigned char *data;
    size_t size;
} YByteLiteral;
typedef struct YByteBuffer {
    int64_t handle;
    size_t size;
    size_t capacity;
    unsigned char *data;
    struct YByteBuffer *next;
    size_t borrows;
    int closed;
    int claimed;
} YByteBuffer;
#ifdef YC_DEBUG_BYTE_BUFFERS
extern _Thread_local YByteBuffer *y_debug_byte_buffers;
extern const YByteLiteral *y_debug_byte_literals;
extern size_t y_debug_byte_literal_count;
#endif
void y_init_byte_literals(const YByteLiteral *literals, size_t count);
int64_t y_process_run(int64_t *memory, YTextResolver resolve);
int64_t y_http_open(int64_t *memory, YTextResolver resolve);
int64_t y_http_read(int64_t *memory);
int64_t y_http_header(const int64_t *memory, YTextResolver resolve);
int64_t y_http_close(const int64_t *memory);
const unsigned char *y_buffer_read_span(int64_t handle, int64_t offset, int64_t count);
const unsigned char *y_buffer_view(const int64_t *memory, int64_t base, size_t *count);
unsigned char *y_buffer_write_span(int64_t handle, int64_t offset, int64_t count);
unsigned char *y_buffer_append_span(int64_t handle, int64_t count);
void y_buffer_commit_append(int64_t handle, int64_t count);
int64_t y_buffer_append_utf8(int64_t handle, YTextView text);
int64_t y_file_open_utf8(YTextView path, int64_t mode);
int64_t y_file_info_utf8(YTextView path, int64_t *fields);
int64_t y_directory_create_utf8(YTextView path);
int64_t y_file_unlink_utf8(YTextView path);
int64_t y_file_replace_utf8(YTextView source, YTextView destination);
int64_t y_file_write_utf8(int64_t handle, YTextView text);
int64_t y_file_write_atomic(YTextView path, const unsigned char *data, size_t count);
int64_t y_file_read_packed(int64_t handle, unsigned char *output, size_t count);
int64_t y_file_write_packed(int64_t handle, const unsigned char *input, size_t count);
int64_t y_tcp_read_packed(int64_t handle, unsigned char *output, int count, int timeout);
int64_t y_tcp_write_packed(int64_t handle, const unsigned char *input, int count);
typedef int64_t (*YThreadEntry)(int64_t *memory, int64_t entry, int worker);
void y_threads_init(YThreadEntry entry, int64_t instruction_count);
int64_t y_thread_call(int64_t *memory, int64_t service);
void y_worker_error_target(jmp_buf *target);
int y_in_worker(void);
int y_register_worker_cleanup(void (*cleanup)(void));
void y_run_worker_cleanup(void);
int64_t y_allocate_host_handle(int network);
void y_args_init(int argc, char **argv);
int64_t y_argument_call(int64_t *memory, int64_t service);
int64_t y_argument_text(const int64_t *memory);
int64_t y_directory_open_utf8(YTextView path);
int64_t y_directory_read_text(int64_t *memory);
int64_t y_working_directory_text(void);
int64_t y_file_read_line_text(const int64_t *memory);
int64_t y_stdin_read_line_text(const int64_t *memory);

static inline int64_t *y_cell(int64_t *memory, int64_t address, int64_t pc) {
    if (address < Y_ETP || address >= Y_MEMORY_SIZE)
        y_fail(pc, "memory address out of range");
    return memory + address;
}

static inline int64_t *y_stack_cell(int64_t *memory, int64_t address, int64_t pc) {
    if (address < 0 || address >= Y_MEMORY_SIZE)
        y_fail(pc, "stack address out of range");
    return memory + address;
}

static inline void y_push_frame(int64_t *memory, int64_t pc) {
    int64_t begin = memory[Y_ESP];
    if (begin < 0 || begin > Y_MEMORY_SIZE - 7) y_fail(pc, "stack address out of range");
    memory[begin] = begin;
    memory[begin + 1] = memory[Y_EBP];
    memory[begin + 2] = memory[Y_EAX];
    memory[begin + 3] = memory[Y_EBX];
    memory[begin + 4] = memory[Y_EFG];
    memory[begin + 5] = memory[Y_ETP];
    memory[Y_ESP] = memory[Y_ETP] = begin + 7;
}

static inline void y_enter_frame(int64_t *memory, int64_t next, int64_t pc) {
    int64_t frame = memory[Y_ETP];
    if (frame < 7 || frame > Y_MEMORY_SIZE) y_fail(pc, "invalid call frame");
    memory[Y_EAX] = memory[frame - 1] = next;
    memory[Y_EBX] = frame - 1;
    memory[Y_EBP] = frame;
}

static inline int64_t y_return_frame(int64_t *memory, int64_t pc) {
    int64_t frame = memory[Y_EBP];
    if (frame < 7 || frame > Y_MEMORY_SIZE) y_fail(pc, "invalid return frame");
    memory[Y_ESP] = memory[frame - 7];
    memory[Y_EBP] = memory[frame - 6];
    memory[Y_EBX] = memory[frame - 4];
    memory[Y_ETP] = memory[frame - 2];
    return memory[Y_EIP] = memory[Y_EFG] = memory[frame - 1];
}

static inline void y_clear_cells(int64_t *memory, int64_t start, int64_t count, int64_t pc) {
    if (start < 0 || start > Y_MEMORY_SIZE - count) y_fail(pc, "memory range outside ordinary cells");
    memset(memory + start, 0, (size_t)count * sizeof(*memory));
}

static inline int y_i64_add_overflow(int64_t a, int64_t b, int64_t *result) {
#if defined(_MSC_VER) && !defined(__clang__)
    if ((b > 0 && a > INT64_MAX - b) || (b < 0 && a < INT64_MIN - b)) return 1;
    *result = a + b;
    return 0;
#else
    return __builtin_add_overflow(a, b, result);
#endif
}

static inline int64_t y_add(int64_t a, int64_t b, int64_t pc) {
    int64_t result;
    if (y_i64_add_overflow(a, b, &result)) y_fail(pc, "integer overflow");
    return result;
}

static inline int64_t y_range_step(int64_t current, int64_t stride, int64_t stop, int64_t pc) {
    if (!stride) y_fail(pc, "range step must not be zero");
    int64_t next;
    return y_i64_add_overflow(current, stride, &next) ? stop : next;
}

static inline int64_t y_range_length(int64_t *memory, int64_t start, int64_t pc) {
    if (start < Y_ETP || start > Y_MEMORY_SIZE - 3)
        y_fail(pc, "range storage out of bounds");
    int64_t first = memory[start];
    int64_t stop = memory[start + 1];
    int64_t stride = memory[start + 2];
    if (!stride) y_fail(pc, "range step must not be zero");
    if (stride > 0 ? first >= stop : first <= stop) return 0;

    /* Unsigned differences also represent ranges crossing both signed endpoints. */
    uint64_t distance = stride > 0 ? (uint64_t)stop - (uint64_t)first : (uint64_t)first - (uint64_t)stop;
    uint64_t step = stride > 0 ? (uint64_t)stride : UINT64_C(0) - (uint64_t)stride;
    uint64_t length = 1 + (distance - 1) / step;
    if (length > INT64_MAX) y_fail(pc, "range length exceeds Y int");
    return (int64_t)length;
}

static inline int64_t y_check_index(int64_t value, int64_t bound, int64_t pc) {
    if (value < 0 || value >= bound) y_fail_index(pc, value, bound);
    return value;
}

static inline int64_t y_sub(int64_t a, int64_t b, int64_t pc) {
#if defined(_MSC_VER) && !defined(__clang__)
    if ((b > 0 && a < INT64_MIN + b) || (b < 0 && a > INT64_MAX + b))
        y_fail(pc, "integer overflow");
    return a - b;
#else
    int64_t result;
    if (__builtin_sub_overflow(a, b, &result)) y_fail(pc, "integer overflow");
    return result;
#endif
}

static inline int64_t y_mul(int64_t a, int64_t b, int64_t pc) {
#if defined(_MSC_VER) && !defined(__clang__)
    int64_t high;
    int64_t result = _mul128(a, b, &high);
    if (high != (result < 0 ? -1 : 0)) y_fail(pc, "integer overflow");
    return result;
#else
    int64_t result;
    if (__builtin_mul_overflow(a, b, &result)) y_fail(pc, "integer overflow");
    return result;
#endif
}

static inline int64_t y_indexed(int64_t *memory, int64_t address, int64_t index_base,
                               int64_t delta, int64_t bound, int64_t scale, int64_t pc) {
    int64_t index = *y_cell(memory, y_add(index_base, delta, pc), pc);
    if (bound) index = y_check_index(index, bound, pc);
    return y_add(address, y_mul(index, scale, pc), pc);
}

/* The reference Runner uses floor division, with remainder of the divisor's sign. */
static inline int64_t y_div(int64_t a, int64_t b, int64_t pc) {
    if (!b) y_fail(pc, "division by zero");
    if (a == INT64_MIN && b == -1) y_fail(pc, "integer overflow");
    int64_t remainder = a % b;
    return a / b - (remainder != 0 && (remainder < 0) != (b < 0));
}

static inline int64_t y_mod(int64_t a, int64_t b, int64_t pc) {
    if (!b) y_fail(pc, "division by zero");
    if (b == -1) return 0;
    int64_t remainder = a % b;
    return remainder != 0 && (remainder < 0) != (b < 0) ? remainder + b : remainder;
}

#endif
