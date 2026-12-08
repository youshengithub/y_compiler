#include "native_text_search.h"

#include <string.h>

static size_t next_boundary(YTextView source, size_t position) {
    if (position < source.bytes) ++position;
    while (position < source.bytes && (source.data[position] & 0xc0) == 0x80) ++position;
    return position;
}

static void write_replaced(unsigned char *output, const YTextMatcher *matcher, YTextView source,
                           YTextView replacement, size_t matches) {
    size_t start = 0, search = 0;
    for (size_t i = 0; i < matches; ++i) {
        size_t match = matcher->needle.bytes ? y_match_text_from(matcher, source, search) : search;
        size_t copy = match - start;
        if (copy) memcpy(output, source.data + start, copy);
        output += copy;
        if (replacement.bytes) memcpy(output, replacement.data, replacement.bytes);
        output += replacement.bytes;
        start = match + matcher->needle.bytes;
        search = matcher->needle.bytes ? start : next_boundary(source, match);
    }
    if (start < source.bytes) memcpy(output, source.data + start, source.bytes - start);
}

int64_t y_replace_text(YTextView source, YTextView old, YTextView replacement, int64_t limit) {
    if (!limit || old.bytes > source.bytes || (!old.bytes && !replacement.bytes))
        return y_owned_text_join(source, (YTextView){0});

    size_t maximum = limit < 0 || (uint64_t)limit > SIZE_MAX ? SIZE_MAX : (size_t)limit;
    YTextMatcher matcher;
    y_init_text_matcher(&matcher, old);
    size_t matches = y_count_text_matches(&matcher, source, maximum);
    size_t retained = source.bytes - matches * old.bytes;
    int64_t owner = -1;
    if (!replacement.bytes || matches <= (SIZE_MAX - retained) / replacement.bytes) {
        size_t length = retained + matches * replacement.bytes;
        size_t characters = source.characters - matches * old.characters + matches * replacement.characters;
        unsigned char *output;
        owner = y_alloc_owned_text(length, characters, &output);
        if (owner >= 0) write_replaced(output, &matcher, source, replacement, matches);
    }
    y_close_text_matcher(&matcher);
    return owner;
}
