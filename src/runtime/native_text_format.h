#ifndef Y_NATIVE_TEXT_FORMAT_H
#define Y_NATIVE_TEXT_FORMAT_H

#include "native_runtime.h"

typedef int (*YTextFormatWriter)(void *context, size_t offset, YTextView part);

typedef struct {
    YTextFormatWriter write;
    void *context;
    size_t bytes;
    size_t characters;
    size_t capacity;
} YTextFormatOutput;

int64_t y_format_text(YTextView pattern, const int64_t *values, size_t count, YTextResolver resolve);
int y_render_text_format(YTextView pattern, const int64_t *values, size_t count, YTextResolver resolve,
                         YTextFormatOutput *output);
int64_t y_print_text_format(YTextView pattern, const int64_t *values, size_t count, YTextResolver resolve, int64_t pc);

#endif
