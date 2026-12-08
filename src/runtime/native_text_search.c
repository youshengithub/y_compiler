#include "native_text_search.h"

#include <stdlib.h>
#include <string.h>

static size_t linear_scan(YTextView source, YTextView needle, int reverse) {
    size_t end = source.bytes - needle.bytes;
    for (size_t offset = 0; offset <= end; ++offset) {
        size_t at = reverse ? end - offset : offset;
        if (source.data[at] == needle.data[0] && !memcmp(source.data + at, needle.data, needle.bytes))
            return at;
    }
    return SIZE_MAX;
}

static unsigned char search_byte(YTextView value, size_t offset, int reverse) {
    return value.data[reverse ? value.bytes - 1 - offset : offset];
}

static size_t advance(YTextView needle, const size_t *prefix, size_t matched, unsigned char value, int reverse) {
    while (matched && search_byte(needle, matched, reverse) != value) matched = prefix[matched - 1];
    return matched + (search_byte(needle, matched, reverse) == value);
}

static void init_text_matcher(YTextMatcher *matcher, YTextView needle, int reverse) {
    matcher->needle = needle;
    matcher->prefix = NULL;
    if (needle.bytes <= 4 || needle.bytes > SIZE_MAX / sizeof *matcher->prefix) return;

    size_t *prefix = matcher->local_prefix;
    if (needle.bytes > sizeof matcher->local_prefix / sizeof *prefix)
        prefix = malloc(needle.bytes * sizeof *prefix);
    if (!prefix) return;
    matcher->prefix = prefix;
    prefix[0] = 0;
    for (size_t i = 1; i < needle.bytes; ++i) {
        prefix[i] = advance(needle, prefix, prefix[i - 1], search_byte(needle, i, reverse), reverse);
    }
}

void y_init_text_matcher(YTextMatcher *matcher, YTextView needle) {
    init_text_matcher(matcher, needle, 0);
}

static size_t match_text_bytes(const YTextMatcher *matcher, YTextView source, int reverse) {
    const YTextView needle = matcher->needle;
    if (!needle.bytes) return 0;
    if (needle.bytes > source.bytes) return SIZE_MAX;
    if (!matcher->prefix) return linear_scan(source, needle, reverse);
    size_t matched = 0;
    for (size_t i = 0; i < source.bytes; ++i) {
        matched = advance(needle, matcher->prefix, matched, search_byte(source, i, reverse), reverse);
        if (matched == needle.bytes) return reverse ? source.bytes - 1 - i : i + 1 - needle.bytes;
    }
    return SIZE_MAX;
}

size_t y_match_text_bytes(const YTextMatcher *matcher, YTextView source) {
    return match_text_bytes(matcher, source, 0);
}

size_t y_match_text_from(const YTextMatcher *matcher, YTextView source, size_t start) {
    if (start > source.bytes || matcher->needle.bytes > source.bytes - start) return SIZE_MAX;
    YTextView suffix = {source.data + start, source.bytes - start, 0};
    size_t position = y_match_text_bytes(matcher, suffix);
    return position == SIZE_MAX ? SIZE_MAX : start + position;
}

size_t y_count_text_matches(const YTextMatcher *matcher, YTextView source, size_t limit) {
    if (!matcher->needle.bytes)
        return source.characters < limit ? source.characters + 1 : limit;

    size_t count = 0, start = 0;
    while (count < limit) {
        size_t position = y_match_text_from(matcher, source, start);
        if (position == SIZE_MAX) break;
        start = position + matcher->needle.bytes;
        ++count;
    }
    return count;
}

void y_close_text_matcher(YTextMatcher *matcher) {
    if (matcher->prefix != matcher->local_prefix) free(matcher->prefix);
}

static size_t find_text_bytes(YTextView source, YTextView needle, int reverse) {
    if (!needle.bytes) return reverse ? source.bytes : 0;
    if (needle.bytes > source.bytes) return SIZE_MAX;
    YTextMatcher matcher;
    init_text_matcher(&matcher, needle, reverse);
    size_t found = match_text_bytes(&matcher, source, reverse);
    y_close_text_matcher(&matcher);
    return found;
}

size_t y_find_text_bytes(YTextView source, YTextView needle) {
    return find_text_bytes(source, needle, 0);
}

static int64_t find_text_index(YTextView source, YTextView needle, int reverse) {
    size_t found = find_text_bytes(source, needle, reverse);
    if (found == SIZE_MAX) return -1;
    if (source.characters == source.bytes) return (int64_t)found;
    if (found > source.bytes - found) {
        int64_t characters = (int64_t)source.characters;
        for (size_t i = found; i < source.bytes; ++i) characters -= (source.data[i] & 0xc0) != 0x80;
        return characters;
    }
    int64_t characters = 0;
    for (size_t i = 0; i < found; ++i) characters += (source.data[i] & 0xc0) != 0x80;
    return characters;
}

int64_t y_find_text(YTextView source, YTextView needle) {
    return find_text_index(source, needle, 0);
}

int64_t y_rfind_text(YTextView source, YTextView needle) {
    return find_text_index(source, needle, 1);
}

int64_t y_count_text(YTextView source, YTextView needle) {
    if (needle.bytes > source.bytes) return 0;
    YTextMatcher matcher;
    y_init_text_matcher(&matcher, needle);
    size_t count = y_count_text_matches(&matcher, source, SIZE_MAX);
    y_close_text_matcher(&matcher);
    return (int64_t)count;
}
