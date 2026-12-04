#include "native_runtime.h"
#include "native_text.h"

#include <stdlib.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#endif

static int argument_count;
static YHostChar **arguments;

#ifdef _WIN32
static void cleanup_arguments(void) {
    LocalFree(arguments);
}
#endif

void y_args_init(int argc, char **argv) {
#ifdef _WIN32
    (void)argc;
    (void)argv;
    arguments = CommandLineToArgvW(GetCommandLineW(), &argument_count);
    if (arguments && atexit(cleanup_arguments) != 0) {
        LocalFree(arguments);
        arguments = NULL;
    }
#else
    argument_count = argc;
    arguments = argv;
#endif
}

int64_t y_argument_call(int64_t *memory, int64_t service) {
    if (!arguments) return -1;
    int64_t count = argument_count > 0 ? argument_count - 1 : 0;
    if (service == 22) return count;

    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return -1;
    int64_t index = memory[frame], destination = memory[frame + 1], capacity = memory[frame + 2];
    if (index < 0 || index >= count || capacity < 1 || capacity > Y_MEMORY_SIZE
        || destination < 0 || destination > Y_MEMORY_SIZE - capacity)
        return -1;
    return y_store_text(arguments[index + 1], memory + destination, capacity);
}
