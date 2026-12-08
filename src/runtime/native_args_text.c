#include "native_args.h"
#include "native_runtime.h"

int64_t y_argument_text(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame >= Y_MEMORY_SIZE) return -1;
    const YHostChar *argument = y_argument_at(memory[frame]);
    return argument ? y_copy_host_text(argument) : -1;
}
