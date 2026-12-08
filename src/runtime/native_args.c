#include "native_runtime.h"
#include "native_args.h"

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

const YHostChar *y_argument_at(int64_t index) {
    return arguments && argument_count > 0 && index >= 0 && index < argument_count - 1
        ? arguments[index + 1] : NULL;
}

int64_t y_argument_call(int64_t *memory, int64_t service) {
    if (!arguments) return -1;
    int64_t count = argument_count > 0 ? argument_count - 1 : 0;
    if (service == 22) return count;

    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 3) return -1;
    int64_t index = memory[frame], destination = memory[frame + 1], capacity = memory[frame + 2];
    const YHostChar *argument = y_argument_at(index);
    if (!argument || capacity < 1 || capacity > Y_MEMORY_SIZE
        || destination < 0 || destination > Y_MEMORY_SIZE - capacity)
        return -1;
    return y_store_text(argument, memory + destination, capacity);
}
