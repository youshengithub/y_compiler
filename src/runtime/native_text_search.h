#ifndef Y_NATIVE_TEXT_SEARCH_H
#define Y_NATIVE_TEXT_SEARCH_H

#include "native_runtime.h"

typedef struct {
    YTextView needle;
    size_t *prefix;
    size_t local_prefix[64];
} YTextMatcher;

void y_init_text_matcher(YTextMatcher *matcher, YTextView needle);
size_t y_match_text_bytes(const YTextMatcher *matcher, YTextView source);
size_t y_match_text_from(const YTextMatcher *matcher, YTextView source, size_t start);
size_t y_count_text_matches(const YTextMatcher *matcher, YTextView source, size_t limit);
void y_close_text_matcher(YTextMatcher *matcher);

#endif
