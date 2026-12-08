#include "native_runtime.h"
#include "native_text.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef Y_WIN32_WIDGETS
#ifdef _WIN32
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0602
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
typedef HMODULE Module;
static Module open_tcl(void) {
    return LoadLibraryExW(L"tcl86t.dll", NULL, LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
}
static Module open_tk(void) {
    return LoadLibraryExW(L"tk86t.dll", NULL, LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
}
static void *symbol(Module module, const char *name) {
    return (void *)GetProcAddress(module, name);
}
#else
#include <dlfcn.h>
typedef void *Module;
static Module open_tcl(void) { return dlopen("libtcl8.6.so", RTLD_NOW | RTLD_GLOBAL); }
static Module open_tk(void) { return dlopen("libtk8.6.so", RTLD_NOW | RTLD_LOCAL); }
static void *symbol(Module module, const char *name) { return dlsym(module, name); }
#endif

typedef struct Tcl_Interp Tcl_Interp;

static _Thread_local const char *gui_executable;
static _Thread_local const char *gui_script;
static _Thread_local int attempted;
static _Thread_local Tcl_Interp *interpreter;
static _Thread_local int (*evaluate)(Tcl_Interp *, const char *);
static _Thread_local const char *(*set_variable)(Tcl_Interp *, const char *, const char *, int);
static _Thread_local const char *(*get_result)(Tcl_Interp *);

void y_gui_init(const char *executable, const char *script) {
    gui_executable = executable;
    gui_script = script;
}

static int load_gui(void) {
    if (interpreter) return 1;
    if (!gui_script || attempted) return 0;
    attempted = 1;
    Module tcl = open_tcl();
    if (!tcl) return 0;
    Module tk = open_tk();
    if (!tk) return 0;

    Tcl_Interp *(*create)(void);
    void (*destroy)(Tcl_Interp *);
    void (*find_executable)(const char *);
    int (*initialize_tcl)(Tcl_Interp *);
    int (*initialize_tk)(Tcl_Interp *);
#define IMPORT(pointer, module, name) do {                  \
        void *address = symbol((module), (name));           \
        if (!address) return 0;                             \
        _Static_assert(sizeof(pointer) == sizeof(address), "unsupported function pointer"); \
        memcpy(&(pointer), &address, sizeof(pointer));      \
    } while (0)
    IMPORT(create, tcl, "Tcl_CreateInterp");
    IMPORT(destroy, tcl, "Tcl_DeleteInterp");
    IMPORT(find_executable, tcl, "Tcl_FindExecutable");
    IMPORT(initialize_tcl, tcl, "Tcl_Init");
    IMPORT(evaluate, tcl, "Tcl_Eval");
    IMPORT(set_variable, tcl, "Tcl_SetVar");
    IMPORT(get_result, tcl, "Tcl_GetStringResult");
    IMPORT(initialize_tk, tk, "Tk_Init");
#undef IMPORT
    find_executable(gui_executable);
    Tcl_Interp *candidate = create();
    if (!candidate) return 0;
    static const char local_libraries[] =
        "set yc_executable [info nameofexecutable]\n"
        "if {[file pathtype $yc_executable] eq {absolute}} {\n"
        "    set yc_library [file join [file dirname $yc_executable] lib]\n"
        "    foreach {variable directory marker} {TCL_LIBRARY tcl8.6 init.tcl TK_LIBRARY tk8.6 tk.tcl} {\n"
        "        set yc_path [file join $yc_library $directory]\n"
        "        if {![info exists env($variable)] && [file isfile [file join $yc_path $marker]]} {\n"
        "            set env($variable) $yc_path\n"
        "        }\n"
        "    }\n"
        "    unset yc_library yc_path variable directory marker\n"
        "}\n"
        "unset yc_executable\n";
    if (evaluate(candidate, local_libraries) || initialize_tcl(candidate) ||
        initialize_tk(candidate) || evaluate(candidate, gui_script)) {
        destroy(candidate);
        return 0;
    }
    interpreter = candidate;
    return 1;
}
#endif

static int encode(const int64_t *memory, int64_t start, int64_t length, char *text) {
    if (length < 0 || length > 1024 || start < 0 || start > Y_MEMORY_SIZE - length) return 0;
    unsigned char *bytes = (unsigned char *)text;
    for (int64_t i = 0; i < length; ++i) {
        int64_t point = memory[start + i];
        size_t count = y_encode_utf8(point, bytes);
        if (!point || !count) return 0;
        bytes += count;
    }
    *bytes = 0;
    return 1;
}

#ifdef Y_WIN32_WIDGETS
int64_t y_win_gui_call(int64_t *memory, const int64_t *args, int64_t service,
                       int64_t a, int64_t b, int64_t c, const char *text);
#else
static int set_number(const char *name, int64_t number) {
    char value[32];
    snprintf(value, sizeof value, "%" PRId64, number);
    return set_variable(interpreter, name, value, 0) != NULL;
}

static int64_t store_points(int64_t *destination, int64_t capacity, const char *result) {
    if (strcmp(result, "-1") == 0) return -1;
    if (strcmp(result, "-2") == 0) return -2;
    int64_t count = 0;
    for (const char *position = result; *position;) {
        char *end;
        int64_t point = strtoll(position, &end, 10);
        if (end == position || (*end && *end != ' ') || point <= 0 || point > 0x10FFFF ||
            (point >= 0xD800 && point <= 0xDFFF) || count == capacity - 1) return -1;
        ++count;
        position = *end ? end + 1 : end;
    }
    const char *position = result;
    for (int64_t i = 0; i < count; ++i) {
        char *end;
        destination[i] = strtoll(position, &end, 10);
        position = end;
    }
    destination[count] = 0;
    return count;
}
#endif

int64_t y_gui_call(int64_t *memory, int64_t service) {
    if (y_in_worker()) return -1;
    static const unsigned char arity[] = {4, 5, 1, 1, 1, 3, 1, 1, 3, 1, 2, 3, 1, 1, 2, 4};
    int arity_count;
    if (service >= 48 && service <= 63)
        arity_count = arity[service - 48];
    else if (service == 101 || service == 114)
        arity_count = 3;
    else if (service == 113)
        arity_count = 6;
    else if (service == 106 || service == 108 || service == 123)
        arity_count = 2;
    else if (service == 110)
        arity_count = 1;
    else
        return -1;
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - arity_count) return -1;
    const int64_t *args = memory + frame;
    int64_t a = args[0], b = 0, c = 0;
    char text[4097] = "";
    if (service == 48) {
        a = args[2];
        b = args[3];
        if (a < 1 || a > 4096 || b < 1 || b > 4096 || !encode(memory, args[0], args[1], text)) return -1;
    } else if (a <= 0) {
        return -1;
    } else if (service == 49) {
        b = args[1];
        c = args[2];
        if (b < 1 || b > 8 || (b == 2 && c <= 0) || (b >= 3 && b <= 5 && c < 0) ||
            ((b == 6 || b == 8) && c != 0) || (b == 7 && c != 0 && c != 1 && c != 3) ||
            !encode(memory, args[3], args[4], text)) return -1;
    } else if ((service == 53 || service == 59 || service == 114) && !encode(memory, args[1], args[2], text)) {
        return -1;
    } else if (service == 113) {
        b = args[1];
        c = args[5];
        if ((b != 0 && b != 1) || !encode(memory, args[2], args[3], text)) return -1;
        if (c < 1 || c > Y_MEMORY_SIZE || args[4] < 0 || args[4] > Y_MEMORY_SIZE - c) return -2;
    } else if (service == 56) {
        b = args[2];
        if (b < 1 || b > Y_MEMORY_SIZE || args[1] < 0 || args[1] > Y_MEMORY_SIZE - b) return -2;
    } else if (service == 58) {
        b = args[1];
        if (b < 0 || b > 1) return -1;
    } else if (service == 62 || service == 63) {
        b = args[1];
        if (b < 0) return -1;
        if (service == 63) {
            c = args[3];
            if (c < 1 || c > Y_MEMORY_SIZE || args[2] < 0 || args[2] > Y_MEMORY_SIZE - c) return -2;
        }
    } else if (service == 101) {
        b = args[1];
        c = args[2];
        if (b < 0 || b > c || c < 1 || c > INT32_MAX) return -1;
    } else if (service == 108) {
        b = args[1];
        if (b != 0 && b != 1) return -1;
    } else if (service == 123) {
        b = args[1];
        if (b < 0) return -1;
    } else if (service == 106) {
        b = args[1];
        if (b < 0 || b > INT32_MAX) return -1;
    }

#ifdef Y_WIN32_WIDGETS
    return y_win_gui_call(memory, args, service, a, b, c, text);
#else
    if (!load_gui() || !set_number("yc_op", service) || !set_number("yc_a", a) ||
        !set_number("yc_b", b) || !set_number("yc_c", c) ||
        !set_variable(interpreter, "yc_text", text, 0)) return -1;
    if (evaluate(interpreter, "yc::call $yc_op $yc_a $yc_b $yc_c $yc_text")) return -1;
    const char *result = get_result(interpreter);
    if (service == 56) return store_points(memory + args[1], b, result);
    if (service == 63) return store_points(memory + args[2], c, result);
    if (service == 113) return strcmp(result, "-3") == 0 ? 0 : store_points(memory + args[4], c, result);
    char *end;
    errno = 0;
    int64_t number = strtoll(result, &end, 10);
    return errno || end == result || *end ? -1 : number;
#endif
}
