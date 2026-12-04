#ifndef Y_NATIVE_RUNTIME_H
#define Y_NATIVE_RUNTIME_H

#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum { Y_EAX = -1, Y_EBX = -2, Y_EBP = -3, Y_ESP = -4, Y_EIP = -5,
       Y_EFG = -6, Y_ETP = -7, Y_MEMORY_SIZE = 100000 };

typedef struct {
    int64_t pc;
    int line;
    const char *path;
} YSourceLocation;

_Noreturn void y_fail(int64_t pc, const char *message);
_Noreturn void y_fail_index(int64_t pc, int64_t index, int64_t size);
void y_io_init(void);
void y_init_source_locations(const YSourceLocation *locations, size_t count);
int64_t y_terminal_call(const int64_t *memory);
int64_t y_array_move(int64_t *memory);
int64_t y_array_copy_bytes(int64_t *memory);
int64_t y_crc32_update(const int64_t *memory);
uint32_t y_crc32_packed(const unsigned char *bytes, size_t count);
uint32_t y_crc32_update_packed(const unsigned char *bytes, size_t count, uint32_t state);
void y_flush_stdout(void);
int y_finish(uint8_t status);
int64_t y_read(int64_t pc);
int64_t y_terminal_read_line(int64_t *memory, int64_t pc);
int64_t y_terminal_read_int(int64_t *memory, int64_t pc);
int64_t y_terminal_write_text(const int64_t *memory, int64_t pc);
void y_write(int64_t value, int64_t pc);
void y_write_number(int64_t value, int64_t pc);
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
unsigned char *y_buffer_read_span(int64_t handle, int64_t offset, int64_t count);
unsigned char *y_buffer_append_span(int64_t handle, int64_t count);
void y_buffer_commit_append(int64_t handle, int64_t count);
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

static inline int64_t y_add(int64_t a, int64_t b, int64_t pc) {
    int64_t result;
    if (__builtin_add_overflow(a, b, &result)) y_fail(pc, "integer overflow");
    return result;
}

static inline int64_t y_check_index(int64_t value, int64_t bound, int64_t pc) {
    if (value < 0 || value >= bound) y_fail_index(pc, value, bound);
    return value;
}

static inline int64_t y_sub(int64_t a, int64_t b, int64_t pc) {
    int64_t result;
    if (__builtin_sub_overflow(a, b, &result)) y_fail(pc, "integer overflow");
    return result;
}

static inline int64_t y_mul(int64_t a, int64_t b, int64_t pc) {
    int64_t result;
    if (__builtin_mul_overflow(a, b, &result)) y_fail(pc, "integer overflow");
    return result;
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
