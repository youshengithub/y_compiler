#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"
#include "native_float64.h"
#include "native_foreign_numeric.h"
#include "native_text.h"

#include <inttypes.h>
#include <locale.h>
#include <math.h>
#if !defined(_MSC_VER) || defined(__clang__)
#include <stdatomic.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

float y_float32_from_cell(int64_t bits) {
    uint32_t single = (uint32_t)y_f64_to_f32_bits(bits);
    float value;
    memcpy(&value, &single, sizeof value);
    return value;
}

int64_t y_float32_to_cell(float value) {
    return y_f64_bits((double)value);
}

void y_array_slice(int64_t *memory, int64_t base, int64_t length,
                   int64_t start, int64_t count, int64_t width, int64_t pc) {
    if (length < 0 || start < 0 || count < 0 || start > length || count > length - start) {
        char message[160];
        snprintf(message, sizeof message,
                 "array slice (start %" PRId64 ", length %" PRId64 ") exceeds source length %" PRId64,
                 start, count, length);
        y_fail(pc, message);
    }
    if (base < 0 || base > Y_MEMORY_SIZE || width < 0
        || (width && length > (Y_MEMORY_SIZE - base) / width)) {
        y_fail(pc, "array slice source is outside Y memory");
    }
    memory[Y_EAX] = base + start * width;
    memory[Y_EBX] = count;
}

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
static _Thread_local void (*worker_cleanups[5])(void);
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
#if defined(_MSC_VER) && !defined(__clang__)
    static volatile LONG64 next_file = 1;
    static volatile LONG64 next_socket = 2;
    volatile LONG64 *counter = network ? &next_socket : &next_file;
    int64_t handle = InterlockedCompareExchange64(counter, 0, 0);
    while (handle <= INT64_MAX - 2) {
        int64_t observed = InterlockedCompareExchange64(counter, handle + 2, handle);
        if (observed == handle) return handle;
        handle = observed;
    }
#else
    static _Atomic int64_t next_file = 1;
    static _Atomic int64_t next_socket = 2;
    _Atomic int64_t *counter = network ? &next_socket : &next_file;
    int64_t handle = atomic_load_explicit(counter, memory_order_relaxed);
    while (handle <= INT64_MAX - 2) {
        if (atomic_compare_exchange_weak_explicit(counter, &handle, handle + 2,
                                                  memory_order_relaxed, memory_order_relaxed))
            return handle;
    }
#endif
    return -1;
}

void y_worker_error_target(jmp_buf *target) {
    worker_error_target = target;
}

int y_in_worker(void) {
    return worker_error_target != NULL;
}

static const YSourceLocation *source_location(int64_t pc) {
    size_t start = 0, end = source_location_count;
    while (start < end) {
        size_t middle = start + (end - start) / 2;
        if (source_locations[middle].pc <= pc) start = middle + 1;
        else end = middle;
    }
    return start ? &source_locations[start - 1] : NULL;
}

static void begin_failure(int64_t pc) {
    if (pending_stdout_pc >= 0) (void)fflush(stdout);
    if (pc >= 0) fprintf(stderr, "y runtime: IR instruction %" PRId64 ": ", pc);
    else fputs("y runtime before main: ", stderr);
}

static _Noreturn void end_failure(int64_t pc, int64_t caller) {
    fputc('\n', stderr);
    const YSourceLocation *where = source_location(pc);
    if (where) {
        fprintf(stderr, "  %s:%d\n", where->path, where->line);
    }
    const YSourceLocation *from = caller >= 0 ? source_location(caller) : NULL;
    if (from && (!where || from->line != where->line || strcmp(from->path, where->path) != 0)) {
        fprintf(stderr, "  called from %s:%d\n", from->path, from->line);
    }
    if (worker_error_target) longjmp(*worker_error_target, 1);
    exit(1);
}

static _Noreturn void fail_at(int64_t pc, const char *message, int64_t caller) {
    begin_failure(pc);
    fputs(message, stderr);
    end_failure(pc, caller);
}

_Noreturn void y_fail_assert(int64_t pc, YTextView message) {
    begin_failure(pc);
    fputs("assertion failed", stderr);
    if (message.bytes) {
        fputs(": ", stderr);
        (void)fwrite(message.data, 1, message.bytes, stderr);
    }
    end_failure(pc, -1);
}

_Noreturn void y_fail(int64_t pc, const char *message) {
    fail_at(pc, message, -1);
}

_Noreturn void y_fail_foreign(const int64_t *memory, int64_t pc, const char *message) {
    int64_t frame = memory[Y_EBP];
    int64_t caller = -1;
    if (frame >= 7 && frame <= Y_MEMORY_SIZE && memory[frame - 7] == frame - 7 && memory[frame - 1] > 0)
        caller = memory[frame - 1] - 1;
    fail_at(pc, message, caller);
}

_Noreturn void y_fail_foreign_at(int64_t pc, int64_t caller, const char *message) {
    fail_at(pc, message, caller);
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

int64_t y_text_length(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 2) return -1;
    int64_t start = memory[frame], capacity = memory[frame + 1];
    if (capacity < 0 || capacity > Y_MEMORY_SIZE || start < 0 || start > Y_MEMORY_SIZE - capacity) return -1;
    int64_t length = 0;
    while (length < capacity && memory[start + length] != 0) ++length;
    return length;
}

#ifndef _WIN32
static locale_t activate_c_decimal(locale_t *previous) {
    locale_t locale = newlocale(LC_NUMERIC_MASK, "C", (locale_t)0);
    if (!locale) return (locale_t)0;
    *previous = uselocale(locale);
    if (*previous) return locale;
    freelocale(locale);
    return (locale_t)0;
}

static void restore_decimal_locale(locale_t locale, locale_t previous) {
    uselocale(previous);
    freelocale(locale);
}
#endif

static int parse_c_decimal(const char *text, double *number) {
    char *end;
#ifdef _WIN32
    _locale_t locale = _create_locale(LC_NUMERIC, "C");
    if (!locale) return 0;
    *number = _strtod_l(text, &end, locale);
    _free_locale(locale);
#else
    locale_t previous;
    locale_t locale = activate_c_decimal(&previous);
    if (!locale) return 0;
    *number = strtod(text, &end);
    restore_decimal_locale(locale, previous);
#endif
    if (end == text || !isfinite(*number)) return 0;
    end += strspn(end, " \t\r\n\v\f");
    return *end == '\0';
}

static int decimal_character(int64_t point) {
    return point > 0 && point <= 127 && strchr("0123456789+-.eE \t\r\n\v\f", (int)point) != NULL;
}

int64_t y_parse_real(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return 0;
    int64_t source = memory[frame], count = memory[frame + 1], destination = memory[frame + 2];
    if (count <= 0 || count > Y_MEMORY_SIZE || source < 0 || source > Y_MEMORY_SIZE - count ||
        destination < 0 || destination >= Y_MEMORY_SIZE) return 0;

    char scratch[128];
    char *text = (size_t)count < sizeof scratch ? scratch : malloc((size_t)count + 1);
    if (!text) return 0;
    int64_t i = 0;
    for (; i < count; ++i) {
        int64_t point = memory[source + i];
        if (!decimal_character(point)) break;
        text[i] = (char)point;
    }
    text[i] = '\0';
    double number;
    int parsed = i == count && parse_c_decimal(text, &number);
    if (text != scratch) free(text);
    if (parsed) memory[destination] = y_f64_bits(number);
    return parsed;
}

static int decimal_digit(unsigned char point) {
    return point >= '0' && point <= '9';
}

int64_t y_parse_real_text(int64_t *memory, YTextResolver resolve) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 2) return 0;
    int64_t destination = memory[frame + 1];
    YTextView source;
    if (destination < 0 || destination >= Y_MEMORY_SIZE || !resolve(memory[frame], &source) ||
        source.bytes == 0 || source.bytes == SIZE_MAX) return 0;

    char scratch[128];
    char *text = source.bytes < sizeof scratch ? scratch : malloc(source.bytes + 1);
    if (!text) return 0;
    size_t offset = 0, written = 0;
    while (offset < source.bytes) {
        uint32_t point;
        int width = y_decode_utf8_point(source.data, offset, source.bytes, &point);
        if (!width) break;
        if (point == '_') {
            if (offset == 0 || offset + 1 == source.bytes ||
                !decimal_digit(source.data[offset - 1]) || !decimal_digit(source.data[offset + 1])) break;
        } else if (y_unicode_whitespace(point)) {
            text[written++] = ' ';
        } else if (decimal_character(point)) {
            text[written++] = (char)point;
        } else {
            break;
        }
        offset += (size_t)width;
    }
    text[written] = '\0';
    double number;
    int parsed = offset == source.bytes && parse_c_decimal(text, &number);
    if (text != scratch) free(text);
    if (parsed) memory[destination] = y_f64_bits(number);
    return parsed;
}

#define Y_F64_DECIMAL_LIMBS 86
#define Y_F64_DECIMAL_BASE UINT32_C(1000000000)

static int exact_f64_digits(uint64_t magnitude, char *digits, int *decimal_exponent) {
    static const uint32_t powers_of_five[] = {
        1, 5, 25, 125, 625, 3125, 15625, 78125, 390625, 1953125,
        9765625, 48828125, 244140625, 1220703125
    };
    const uint64_t hidden_bit = UINT64_C(1) << 52;
    uint64_t significand = magnitude & (hidden_bit - 1);
    int binary_exponent = (int)(magnitude >> 52);
    if (binary_exponent) {
        significand |= hidden_bit;
        binary_exponent -= 1075;
    } else {
        binary_exponent = -1074;
    }
    while (binary_exponent < 0 && (significand & 1) == 0) {
        significand >>= 1;
        ++binary_exponent;
    }

    // The largest exact expansion of a finite binary64 fits in 767 decimal digits.
    uint32_t words[Y_F64_DECIMAL_LIMBS];
    int used = 0;
    while (significand) {
        words[used++] = (uint32_t)(significand % Y_F64_DECIMAL_BASE);
        significand /= Y_F64_DECIMAL_BASE;
    }
    // Multiplying by 5^n and moving the point by n is equivalent to dividing by 2^n.
    int divide = binary_exponent < 0;
    int batch_limit = divide ? 13 : 29;
    int remaining = divide ? -binary_exponent : binary_exponent;
    while (remaining) {
        int batch = remaining < batch_limit ? remaining : batch_limit;
        uint64_t factor = divide ? powers_of_five[batch] : UINT64_C(1) << batch;
        uint64_t carry = 0;
        for (int i = 0; i < used; ++i) {
            uint64_t product = words[i] * factor + carry;
            words[i] = (uint32_t)(product % Y_F64_DECIMAL_BASE);
            carry = product / Y_F64_DECIMAL_BASE;
        }
        while (carry) {
            if (used == Y_F64_DECIMAL_LIMBS) return 0;
            words[used++] = (uint32_t)(carry % Y_F64_DECIMAL_BASE);
            carry /= Y_F64_DECIMAL_BASE;
        }
        remaining -= batch;
    }
    int length = 0;
    for (int i = used - 1; i >= 0; --i) {
        char block[9];
        uint32_t word = words[i];
        for (int j = 8; j >= 0; --j) {
            block[j] = (char)('0' + word % 10);
            word /= 10;
        }
        int first = 0;
        if (i == used - 1) {
            while (first < 8 && block[first] == '0') ++first;
        }
        memcpy(digits + length, block + first, (size_t)(9 - first));
        length += 9 - first;
    }
    *decimal_exponent = length - 1 + (divide ? binary_exponent : 0);
    return length;
}

int y_format_float64(char text[32], int64_t cell, int digits) {
    if (digits < 1 || digits > 17) return -1;
    uint64_t magnitude = y_f64_magnitude(cell);
    if (magnitude >= Y_F64_INFINITY) {
        const char *label = magnitude > Y_F64_INFINITY ? "nan" : cell < 0 ? "-inf" : "inf";
        size_t length = strlen(label);
        memcpy(text, label, length + 1);
        return (int)length;
    }
    char *output = text;
    if (cell < 0) *output++ = '-';
    if (!magnitude) {
        *output++ = '0';
        *output = '\0';
        return (int)(output - text);
    }

    char decimal[Y_F64_DECIMAL_LIMBS * 9];
    int exponent;
    int length = exact_f64_digits(magnitude, decimal, &exponent);
    if (!length) return -1;
    int kept = length < digits ? length : digits;
    if (kept < length) {
        int round_up = decimal[kept] > '5';
        if (decimal[kept] == '5') {
            // A discarded 5 with no following nonzero digits is an exact tie.
            round_up = (decimal[kept - 1] - '0') % 2 != 0;
            for (int i = kept + 1; i < length && !round_up; ++i) {
                round_up = decimal[i] != '0';
            }
        }
        if (round_up) {
            int last = kept - 1;
            while (last >= 0 && decimal[last] == '9') decimal[last--] = '0';
            if (last >= 0) ++decimal[last];
            else {
                decimal[0] = '1';
                ++exponent;
            }
        }
    }
    while (kept > 1 && decimal[kept - 1] == '0') --kept;
    if (exponent < -4 || exponent >= digits) {
        *output++ = decimal[0];
        if (kept > 1) {
            *output++ = '.';
            memcpy(output, decimal + 1, (size_t)(kept - 1));
            output += kept - 1;
        }
        *output++ = 'e';
        *output++ = exponent < 0 ? '-' : '+';
        int absolute = exponent < 0 ? -exponent : exponent;
        if (absolute >= 100) *output++ = (char)('0' + absolute / 100);
        *output++ = (char)('0' + absolute / 10 % 10);
        *output++ = (char)('0' + absolute % 10);
    } else {
        int point = exponent + 1;
        if (point <= 0) {
            *output++ = '0';
            *output++ = '.';
            for (int i = point; i < 0; ++i) *output++ = '0';
            memcpy(output, decimal, (size_t)kept);
            output += kept;
        } else {
            for (int i = 0; i < point; ++i) *output++ = i < kept ? decimal[i] : '0';
            if (point < kept) {
                *output++ = '.';
                memcpy(output, decimal + point, (size_t)(kept - point));
                output += kept - point;
            }
        }
    }
    *output = '\0';
    return (int)(output - text);
}

int64_t y_format_real(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 4) return -1;
    int64_t value = memory[frame], digits = memory[frame + 1];
    int64_t destination = memory[frame + 2], capacity = memory[frame + 3];
    if (digits < 1 || digits > 17 || capacity < 0 || capacity > Y_MEMORY_SIZE ||
        destination < 0 || destination > Y_MEMORY_SIZE - capacity) return -1;
    char text[32];
    int length = y_format_float64(text, value, (int)digits);
    if (length < 0 || (size_t)length >= sizeof text) return -1;
    if (length >= capacity) return -2;
    for (int i = 0; i <= length; ++i) memory[destination + i] = (unsigned char)text[i];
    return length;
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

#ifdef _WIN32
static DWORD input_console_size, input_console_offset;

static int read_console_unit(void) {
    static WCHAR line[256];
    if (input_console_offset == input_console_size) {
        DWORD size;
        if (!ReadConsoleW(console_in, line, 256, &size, NULL)) {
            if (GetLastError() == ERROR_OPERATION_ABORTED) return -1;
            return -3;
        }
        if (!size) return -1;
        input_console_size = size;
        input_console_offset = 0;
    }
    return line[input_console_offset++];
}
#endif

static int read_character(void) {
#ifdef _WIN32
    if (console_in) {
        int first = read_console_unit();
        if (first == 26) return -1; /* Ctrl+Z */
        if (first >= 0xD800 && first <= 0xDBFF) {
            int second = read_console_unit();
            if (second < 0xDC00 || second > 0xDFFF) {
                if (second >= 0) --input_console_offset;
                return second == -3 ? -3 : -2;
            }
            return 0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00);
        }
        if (first >= 0xDC00 && first <= 0xDFFF) return -2;
        return first;
    }
#endif
    return (int)y_read_utf8_with_recovery(stdin, 1);
}

int y_read_stdin_point(void) {
    static int previous_cr;
    static int eof;
    if (eof) return -1;
    int value = read_character();
    if (previous_cr && value == '\n') value = read_character();
    eof = value == -1;
    previous_cr = value == '\r';
    return previous_cr ? '\n' : value;
}

int64_t y_read(int64_t pc) {
    if (y_in_worker()) y_fail(pc, "workers cannot read shared stdin");
    y_flush_stdout();
    int value = y_read_stdin_point();
#ifdef _WIN32
    if (console_in) {
        if (value == -2) y_fail(pc, "invalid UTF-16 on stdin");
        if (value == -3) y_fail(pc, "could not read the Windows console");
    }
#endif
    if (value == -2) y_fail(pc, "invalid UTF-8 on stdin");
    if (value == -3) y_fail(pc, "could not read stdin");
    return value;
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

static int write_succeeded(FILE *stream, int success, int64_t pc) {
    if (success && stream == stdout && buffered_stdout) {
        pending_stdout_pc = pc;
        return 1;
    }
    if (success && fflush(stream) != EOF) return 1;
    if (stream == stdout) pending_stdout_pc = -1;
    return 0;
}

static void finish_write(FILE *stream, int success, int64_t pc) {
    if (!write_succeeded(stream, success, pc))
        y_fail(pc, stream == stderr ? "could not write stderr" : "could not write stdout");
}

#ifdef _WIN32
static HANDLE output_console(FILE *stream) {
    return stream == stderr ? console_err : console_out;
}

static int console_write_succeeded(HANDLE console, const WCHAR *units, DWORD count) {
    DWORD written;
    return WriteConsoleW(console, units, count, &written, NULL) && written == count;
}

static void console_write(HANDLE console, const WCHAR *units, DWORD count, int64_t pc) {
    if (!console_write_succeeded(console, units, count))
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

static const char *write_utf8_part(FILE *stream, const unsigned char *data, size_t length) {
#ifdef _WIN32
    HANDLE console = output_console(stream);
    if (console) {
        while (length) {
            size_t chunk = length < TEXT_CHUNK ? length : TEXT_CHUNK;
            while (chunk && chunk < length && (data[chunk] & 0xC0) == 0x80) --chunk;
            WCHAR decoded[TEXT_CHUNK], output[TEXT_CHUNK * 2];
            int units = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)data,
                                            (int)chunk, decoded, TEXT_CHUNK);
            if (!units) return "invalid Unicode text";
            DWORD count = 0;
            for (int i = 0; i < units; ++i) {
                if (decoded[i] == '\n') output[count++] = '\r';
                output[count++] = decoded[i];
            }
            if (!console_write_succeeded(console, output, count)) return "could not write to the Windows console";
            data += chunk;
            length -= chunk;
        }
        return NULL;
    }
#endif
    if (length && fwrite(data, 1, length, stream) != length)
        return stream == stderr ? "could not write stderr" : "could not write stdout";
    return NULL;
}

static void write_utf8(FILE *stream, const unsigned char *data, size_t length, int64_t pc) {
    const char *error = write_utf8_part(stream, data, length);
    if (error) {
        if (stream == stdout) pending_stdout_pc = -1;
        y_fail(pc, error);
    }
#ifdef _WIN32
    if (output_console(stream)) return;
#endif
    if (length) finish_write(stream, 1, pc);
}

void y_lock_stdout(void) {
#ifdef _WIN32
    _lock_file(stdout);
#else
    flockfile(stdout);
#endif
}

void y_unlock_stdout(void) {
#ifdef _WIN32
    _unlock_file(stdout);
#else
    funlockfile(stdout);
#endif
}

int y_stdout_write_part(const unsigned char *data, size_t length) {
    return write_utf8_part(stdout, data, length) == NULL;
}

int y_stdout_finish_parts(int64_t pc, int success) {
#ifdef _WIN32
    if (console_out) return success;
#endif
    return write_succeeded(stdout, success, pc);
}

void y_write_utf8(const unsigned char *data, size_t length, int64_t pc) {
    write_utf8(stdout, data, length, pc);
}

void y_write_error_utf8(const unsigned char *data, size_t length, int64_t pc) {
    y_flush_stdout();
    write_utf8(stderr, data, length, pc);
}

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
        if (y_i64_add_overflow(start, i, &address)) {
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

void y_write_float64(int64_t value, int64_t pc) {
    char text[32];
    int length = y_format_float64(text, value, 17);
    if (length < 0 || (size_t)length >= sizeof text) y_fail(pc, "could not format a floating-point value");
    int64_t points[sizeof text];
    for (int i = 0; i < length; ++i) points[i] = (unsigned char)text[i];
    write_text_chunk(stdout, points, (size_t)length, pc);
}

void y_write_error_number(int64_t value, int64_t pc) {
    y_flush_stdout();
    write_number(stderr, value, pc);
}
