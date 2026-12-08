#include "native_directory.h"
#include "native_runtime.h"

#include <stdlib.h>

int64_t y_directory_read_text(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 2) return -1;
    int64_t destination = memory[frame + 1];
    if (destination < Y_ETP || destination >= Y_MEMORY_SIZE) return -1;
    const YHostChar *name;
    int64_t kind;
    int64_t handle = memory[frame];
    int status = y_directory_peek(handle, &name, &kind);
    if (status <= 0) return status;
    int64_t owner = y_copy_host_text(name);
    // Retry allocation failures, but move past an invalid name.
    if (owner != -3) y_directory_consume(handle);
    if (owner > 0) memory[destination] = kind;
    return owner;
}

int64_t y_working_directory_text(void) {
    YHostChar *path = y_host_working_directory();
    if (!path) return -1;
    int64_t owner = y_copy_host_text(path);
    free(path);
    return owner;
}
