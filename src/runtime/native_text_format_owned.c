#include "native_text_format.h"

#include <string.h>

static int copy_format_part(void *destination, size_t offset, YTextView part) {
    memcpy((unsigned char *)destination + offset, part.data, part.bytes);
    return 1;
}

int64_t y_format_text(YTextView pattern, const int64_t *values, size_t count, YTextResolver resolve) {
    YTextFormatOutput measured = {NULL, NULL, 0, 0, SIZE_MAX};
    int result = y_render_text_format(pattern, values, count, resolve, &measured);
    if (result) return result;
    unsigned char *destination;
    int64_t owner = y_alloc_owned_text(measured.bytes, measured.characters, &destination);
    if (owner < 0) return owner;
    YTextFormatOutput output = {copy_format_part, destination, 0, 0, measured.bytes};
    result = y_render_text_format(pattern, values, count, resolve, &output);
    if (result || output.bytes != measured.bytes || output.characters != measured.characters) {
        y_owned_text_close(owner);
        return result ? result : -4;
    }
    return owner;
}
