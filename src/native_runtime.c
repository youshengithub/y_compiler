#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"
#include "native_text.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <fcntl.h>
#include <io.h>

static HANDLE console_in;
static HANDLE console_out;
static HANDLE console_err;

static HANDLE console_handle(DWORD stream) {
    HANDLE handle = GetStdHandle(stream);
    DWORD mode;
    return GetConsoleMode(handle, &mode) ? handle : NULL;
}
#else
#include <signal.h>
#include <unistd.h>
#endif

static int buffered_stdout;
static _Thread_local int64_t pending_stdout_pc = -1;
static _Thread_local jmp_buf *worker_error_target;
static _Thread_local void (*worker_cleanups[4])(void);
static _Thread_local unsigned int worker_cleanup_count;
static const YSourceLocation *source_locations;
static size_t source_location_count;

void y_init_source_locations(const YSourceLocation *locations, size_t count) {
    source_locations = locations;
    source_location_count = count;
}

int y_register_worker_cleanup(void (*cleanup)(void)) {
    if (worker_cleanup_count == sizeof worker_cleanups / sizeof *worker_cleanups) return 0;
    worker_cleanups[worker_cleanup_count++] = cleanup;
    return 1;
}

void y_run_worker_cleanup(void) {
    while (worker_cleanup_count) worker_cleanups[--worker_cleanup_count]();
}

int64_t y_allocate_host_handle(int network) {
    static _Atomic int64_t next_file = 1;
    static _Atomic int64_t next_socket = 2;
    _Atomic int64_t *counter = network ? &next_socket : &next_file;
    int64_t handle = atomic_load_explicit(counter, memory_order_relaxed);
    while (handle <= INT64_MAX - 2) {
        if (atomic_compare_exchange_weak_explicit(counter, &handle, handle + 2,
                                                  memory_order_relaxed, memory_order_relaxed))
            return handle;
    }
    return -1;
}

void y_worker_error_target(jmp_buf *target) {
    worker_error_target = target;
}

int y_in_worker(void) {
    return worker_error_target != NULL;
}

_Noreturn void y_fail(int64_t pc, const char *message) {
    if (pending_stdout_pc >= 0) (void)fflush(stdout);
    fprintf(stderr, "y runtime: IR instruction %" PRId64 ": %s\n", pc, message);
    size_t start = 0, end = source_location_count;
    while (start < end) {
        size_t middle = start + (end - start) / 2;
        if (source_locations[middle].pc <= pc) start = middle + 1;
        else end = middle;
    }
    if (start) {
        const YSourceLocation *where = &source_locations[start - 1];
        fprintf(stderr, "  %s:%d\n", where->path, where->line);
    }
    if (worker_error_target) longjmp(*worker_error_target, 1);
    exit(1);
}

_Noreturn void y_fail_index(int64_t pc, int64_t index, int64_t size) {
    char message[128];
    snprintf(message, sizeof message, "array index out of bounds (index %" PRId64 ", size %" PRId64 ")",
             index, size);
    y_fail(pc, message);
}

int64_t y_terminal_call(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame >= Y_MEMORY_SIZE) return -1;
    int64_t stream = memory[frame];
    if (stream < 0 || stream > 2) return -1;
#ifdef _WIN32
    HANDLE handles[] = {console_in, console_out, console_err};
    return handles[stream] != NULL;
#else
    FILE *files[] = {stdin, stdout, stderr};
    return isatty(fileno(files[stream])) != 0;
#endif
}

void y_io_init(void) {
#ifdef _WIN32
    console_in = console_handle(STD_INPUT_HANDLE);
    console_out = console_handle(STD_OUTPUT_HANDLE);
    console_err = console_handle(STD_ERROR_HANDLE);
    if (!console_in && _fileno(stdin) >= 0) _setmode(_fileno(stdin), _O_BINARY);
    if (!console_out && _fileno(stdout) >= 0) _setmode(_fileno(stdout), _O_BINARY);
    if (!console_err && _fileno(stderr) >= 0) _setmode(_fileno(stderr), _O_BINARY);
#else
    // Report closed-pipe writes with their IR location.
    (void)signal(SIGPIPE, SIG_IGN);
#endif
    const char *buffer = getenv("Y_BUFFER_STDOUT");
    if (!buffer || strcmp(buffer, "1") != 0) return;
#ifdef _WIN32
    if (console_out) return;
#else
    if (isatty(fileno(stdout))) return;
#endif
    buffered_stdout = setvbuf(stdout, NULL, _IOFBF, BUFSIZ) == 0;
}

static int64_t array_move(int64_t *memory, int require_bytes) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return -1;
    int64_t destination = memory[frame], source = memory[frame + 1], count = memory[frame + 2];
    if (count < 0 || count > Y_MEMORY_SIZE ||
        destination < 0 || destination > Y_MEMORY_SIZE - count ||
        source < 0 || source > Y_MEMORY_SIZE - count) return -1;
    if (require_bytes) {
        for (int64_t i = 0; i < count; ++i)
            if ((uint64_t)memory[source + i] > UINT8_MAX) return -1;
    }
    if (count != 0) memmove(memory + destination, memory + source, (size_t)count * sizeof *memory);
    return count;
}

int64_t y_array_move(int64_t *memory) {
    return array_move(memory, 0);
}

int64_t y_array_copy_bytes(int64_t *memory) {
    return array_move(memory, 1);
}

static uint32_t crc32_byte(uint32_t state, unsigned byte) {
    // Four-bit lookup table for the reflected CRC32 polynomial 0xEDB88320.
    static const uint32_t table[16] = {
        0x00000000, 0x1DB71064, 0x3B6E20C8, 0x26D930AC,
        0x76DC4190, 0x6B6B51F4, 0x4DB26158, 0x5005713C,
        0xEDB88320, 0xF00F9344, 0xD6D6A3E8, 0xCB61B38C,
        0x9B64C2B0, 0x86D3D2D4, 0xA00AE278, 0xBDBDF21C,
    };
    state ^= byte;
    state = (state >> 4) ^ table[state & 15];
    return (state >> 4) ^ table[state & 15];
}

uint32_t y_crc32_update_packed(const unsigned char *bytes, size_t count, uint32_t state) {
    for (size_t i = 0; i < count; ++i) state = crc32_byte(state, bytes[i]);
    return state;
}

uint32_t y_crc32_packed(const unsigned char *bytes, size_t count) {
    return y_crc32_update_packed(bytes, count, UINT32_MAX) ^ UINT32_MAX;
}

int64_t y_crc32_update(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return -1;
    int64_t source = memory[frame], count = memory[frame + 1], state = memory[frame + 2];
    if (count < 0 || count > Y_MEMORY_SIZE || source < 0 || source > Y_MEMORY_SIZE - count ||
        (uint64_t)state > UINT32_MAX) return -1;
    uint32_t next = (uint32_t)state;
    for (int64_t i = 0; i < count; ++i) {
        int64_t byte = memory[source + i];
        if ((uint64_t)byte > UINT8_MAX) return -1;
        next = crc32_byte(next, (unsigned)byte);
    }
    return next;
}

void y_flush_stdout(void) {
    int64_t pc = pending_stdout_pc;
    if (pc < 0) return;
    pending_stdout_pc = -1;
    if (fflush(stdout) == EOF) y_fail(pc, "could not write stdout");
}

int y_finish(uint8_t status) {
    y_flush_stdout();
    return status;
}

static int read_utf8(int64_t pc) {
    int64_t point = y_read_utf8(stdin);
    if (point == -2) y_fail(pc, "invalid UTF-8 on stdin");
    if (point == -3) y_fail(pc, "could not read stdin");
    return (int)point;
}

#ifdef _WIN32
static int read_console_unit(int64_t pc) {
    static WCHAR line[256];
    static DWORD size, offset;
    if (offset == size) {
        if (!ReadConsoleW(console_in, line, 256, &size, NULL)) {
            if (GetLastError() == ERROR_OPERATION_ABORTED) return -1;
            y_fail(pc, "could not read the Windows console");
        }
        if (!size) return -1;
        offset = 0;
    }
    return line[offset++];
}
#endif

static int read_character(int64_t pc) {
#ifdef _WIN32
    if (console_in) {
        int first = read_console_unit(pc);
        if (first == 26) return -1; /* Ctrl+Z */
        if (first >= 0xD800 && first <= 0xDBFF) {
            int second = read_console_unit(pc);
            if (second < 0xDC00 || second > 0xDFFF) y_fail(pc, "invalid UTF-16 on stdin");
            return 0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00);
        }
        if (first >= 0xDC00 && first <= 0xDFFF) y_fail(pc, "invalid UTF-16 on stdin");
        return first;
    }
#endif
    return read_utf8(pc);
}

int64_t y_read(int64_t pc) {
    if (y_in_worker()) y_fail(pc, "workers cannot read shared stdin");
    y_flush_stdout();
    static int previous_cr;
    static int eof;
    if (eof) return -1;
    int value = read_character(pc);
    if (previous_cr && value == '\n') value = read_character(pc);
    eof = value == -1;
    previous_cr = value == '\r';
    return previous_cr ? '\n' : value;
}

int64_t y_terminal_read_line(int64_t *memory, int64_t pc) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return -2;
    int64_t destination = memory[frame], capacity = memory[frame + 1];
    int64_t result = memory[frame + 2];
    if (destination < Y_ETP || destination >= Y_MEMORY_SIZE ||
        capacity <= 0 || capacity > Y_MEMORY_SIZE - destination ||
        result < Y_ETP || result >= Y_MEMORY_SIZE) return -2;
    int64_t character = y_read(pc);
    if (character < 0) {
        memory[destination] = 0;
        return -1;
    }
    int64_t count = 0;
    int complete = 1;
    while (character >= 0 && character != '\n') {
        if (count < capacity - 1) {
            memory[destination + count] = character;
            ++count;
        } else {
            complete = 0;
        }
        character = y_read(pc);
    }
    memory[destination + count] = 0;
    memory[result] = count;
    return complete;
}

static int is_input_space(int64_t point) {
    return point == ' ' || (point >= '\t' && point <= '\r');
}

int64_t y_terminal_read_int(int64_t *memory, int64_t pc) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame >= Y_MEMORY_SIZE) return 0;
    int64_t destination = memory[frame];
    if (destination < Y_ETP || destination >= Y_MEMORY_SIZE) return 0;
    int64_t character;
    do {
        character = y_read(pc);
    } while (is_input_space(character));
    if (character < 0) return -1;
    int negative = character == '-';
    if (negative || character == '+') character = y_read(pc);

    int64_t value = 0;
    int valid = 1, digits = 0;
    int last = negative ? 8 : 7;
    while (character >= 0 && !is_input_space(character)) {
        if (character < '0' || character > '9') {
            valid = 0;
        } else if (valid) {
            int digit = (int)(character - '0');
            if (value < -INT64_C(922337203685477580) ||
                (value == -INT64_C(922337203685477580) && digit > last)) {
                valid = 0;
            } else {
                value = value * 10 - digit;
                digits = 1;
            }
        }
        character = y_read(pc);
    }
    if (!valid || !digits) return 0;
    memory[destination] = negative ? value : -value;
    return 1;
}

static void finish_write(FILE *stream, int success, int64_t pc) {
    if (success && stream == stdout && buffered_stdout) {
        pending_stdout_pc = pc;
    } else if (!success || fflush(stream) == EOF) {
        if (stream == stdout) pending_stdout_pc = -1;
        y_fail(pc, stream == stderr ? "could not write stderr" : "could not write stdout");
    }
}

#ifdef _WIN32
static HANDLE output_console(FILE *stream) {
    return stream == stderr ? console_err : console_out;
}

static void console_write(HANDLE console, const WCHAR *units, DWORD count, int64_t pc) {
    DWORD written;
    if (!WriteConsoleW(console, units, count, &written, NULL) || written != count)
        y_fail(pc, "could not write to the Windows console");
}
#endif

static int is_unicode_scalar(int64_t value) {
    return value >= 0 && value <= 0x10FFFF && (value < 0xD800 || value > 0xDFFF);
}

#ifdef _WIN32
static DWORD encode_console(int64_t value, WCHAR *units) {
    if (value == '\n') {
        units[0] = '\r';
        units[1] = '\n';
        return 2;
    }
    if (value < 0x10000) {
        units[0] = (WCHAR)value;
        return 1;
    }
    units[0] = (WCHAR)(0xD800 + ((value - 0x10000) >> 10));
    units[1] = (WCHAR)(0xDC00 + ((value - 0x10000) & 0x3FF));
    return 2;
}
#endif

static void write_character(FILE *stream, int64_t value, int64_t pc) {
    if (!is_unicode_scalar(value)) y_fail(pc, "invalid Unicode character");
#ifdef _WIN32
    HANDLE console = output_console(stream);
    if (console) {
        WCHAR units[2];
        DWORD count = encode_console(value, units);
        console_write(console, units, count, pc);
        return;
    }
#endif
    unsigned char bytes[4];
    size_t count = y_encode_utf8(value, bytes);
    finish_write(stream, fwrite(bytes, 1, count, stream) == count, pc);
}

enum { TEXT_CHUNK = 256 };

static void write_text_chunk(FILE *stream, const int64_t *points, size_t count, int64_t pc) {
    if (stream == stderr) y_flush_stdout();
#ifdef _WIN32
    HANDLE console = output_console(stream);
    if (console) {
        WCHAR units[TEXT_CHUNK * 2];
        DWORD size = 0;
        for (size_t i = 0; i < count; ++i) size += encode_console(points[i], units + size);
        console_write(console, units, size, pc);
        return;
    }
#endif
    unsigned char bytes[TEXT_CHUNK * 4];
    size_t size = 0;
    for (size_t i = 0; i < count; ++i) size += y_encode_utf8(points[i], bytes + size);
    finish_write(stream, fwrite(bytes, 1, size, stream) == size, pc);
}

int64_t y_terminal_write_text(const int64_t *memory, int64_t pc) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return -1;
    int64_t start = memory[frame], length = memory[frame + 1], stream = memory[frame + 2];
    if (stream != 1 && stream != 2) return -1;
    FILE *output = stream == 1 ? stdout : stderr;
    int64_t points[TEXT_CHUNK];
    size_t count = 0;
    const char *error = NULL;
    for (int64_t i = 0; i < length; ++i) {
        int64_t address;
        if (__builtin_add_overflow(start, i, &address)) {
            error = "integer overflow";
            break;
        }
        if (address < Y_ETP || address >= Y_MEMORY_SIZE) {
            error = "memory address out of range";
            break;
        }
        int64_t point = memory[address];
        if (!point) break;
        if (!is_unicode_scalar(point)) {
            error = "invalid Unicode character";
            break;
        }
        points[count++] = point;
        if (count == TEXT_CHUNK) {
            write_text_chunk(output, points, count, pc);
            count = 0;
        }
    }
    if (count) write_text_chunk(output, points, count, pc);
    if (error) y_fail(pc, error);
    return 0;
}

static void write_number(FILE *stream, int64_t value, int64_t pc) {
#ifdef _WIN32
    HANDLE console = output_console(stream);
    if (console) {
        WCHAR units[20];
        WCHAR *end = units + 20, *start = end;
        uint64_t magnitude = (uint64_t)value;
        if (value < 0) magnitude = 0 - magnitude;
        do {
            *--start = (WCHAR)('0' + magnitude % 10);
            magnitude /= 10;
        } while (magnitude);
        if (value < 0) *--start = '-';
        console_write(console, start, (DWORD)(end - start), pc);
        return;
    }
#endif
    finish_write(stream, fprintf(stream, "%" PRId64, value) >= 0, pc);
}

void y_write(int64_t value, int64_t pc) {
    write_character(stdout, value, pc);
}

void y_write_error(int64_t value, int64_t pc) {
    y_flush_stdout();
    write_character(stderr, value, pc);
}

void y_write_number(int64_t value, int64_t pc) {
    write_number(stdout, value, pc);
}

void y_write_error_number(int64_t value, int64_t pc) {
    y_flush_stdout();
    write_number(stderr, value, pc);
}
