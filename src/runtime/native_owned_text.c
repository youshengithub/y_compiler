#include "native_runtime.h"
#include "native_foreign_text.h"
#include "native_text.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

#ifdef YC_DEBUG_OWNED_TEXT
_Thread_local YOwnedText *y_debug_owned_texts;
#define Y_TEXT_NEXT(item) ((item)->bucket_next)
#else
#define Y_TEXT_NEXT(item) ((item)->next)
#endif
enum { Y_INLINE_TEXT_BUCKETS = 32 };
static _Thread_local YOwnedText *inline_buckets[Y_INLINE_TEXT_BUCKETS];
static _Thread_local YOwnedText **heap_buckets;
static _Thread_local size_t bucket_count = Y_INLINE_TEXT_BUCKETS;
static _Thread_local size_t text_count;
static _Thread_local int cleanup_registered;

static size_t text_bucket(int64_t handle, size_t capacity) {
    uint64_t hash = (uint64_t)handle;
    hash ^= hash >> 33;
    hash *= UINT64_C(0xff51afd7ed558ccd);
    return (size_t)(hash ^ (hash >> 33)) & (capacity - 1);
}

static YOwnedText **text_buckets(void) {
    return heap_buckets ? heap_buckets : inline_buckets;
}

static YOwnedText **owned_text_slot(int64_t handle) {
    YOwnedText **slot = &text_buckets()[text_bucket(handle, bucket_count)];
    while (*slot && (*slot)->handle != handle) slot = &Y_TEXT_NEXT(*slot);
    return slot;
}

static void resize_text_buckets(size_t capacity) {
    if (capacity == bucket_count || capacity > SIZE_MAX / sizeof(*heap_buckets)) return;
    YOwnedText **previous = text_buckets();
    YOwnedText **index = inline_buckets;
    if (capacity > Y_INLINE_TEXT_BUCKETS) {
        index = calloc(capacity, sizeof(*index));
        if (!index) return;
    } else {
        memset(inline_buckets, 0, sizeof inline_buckets);
    }
    for (size_t old = 0; old < bucket_count; ++old) {
        YOwnedText *text = previous[old];
        while (text) {
            YOwnedText *next = Y_TEXT_NEXT(text);
            size_t bucket = text_bucket(text->handle, capacity);
            Y_TEXT_NEXT(text) = index[bucket];
            index[bucket] = text;
            text = next;
        }
    }
    free(heap_buckets);
    heap_buckets = capacity > Y_INLINE_TEXT_BUCKETS ? index : NULL;
    bucket_count = capacity;
}

static void cleanup_owned_texts(void) {
    YOwnedText **index = text_buckets();
    for (size_t bucket = 0; bucket < bucket_count; ++bucket) {
        YOwnedText *text = index[bucket];
        while (text) {
            YOwnedText *next = Y_TEXT_NEXT(text);
            free(text);
            text = next;
        }
    }
#ifdef YC_DEBUG_OWNED_TEXT
    y_debug_owned_texts = NULL;
#endif
    free(heap_buckets);
    heap_buckets = NULL;
    memset(inline_buckets, 0, sizeof inline_buckets);
    bucket_count = Y_INLINE_TEXT_BUCKETS;
    text_count = 0;
}

int64_t y_alloc_owned_text(size_t length, size_t characters, unsigned char **destination) {
    if (length > SIZE_MAX - sizeof(YOwnedText) - 1 || length > INT64_MAX) return -1;
    if (!cleanup_registered) {
        int registered = y_in_worker() ? y_register_worker_cleanup(cleanup_owned_texts)
                                       : atexit(cleanup_owned_texts) == 0;
        if (!registered) return -1;
        cleanup_registered = 1;
    }
    YOwnedText *text = malloc(sizeof(*text) + length + 1);
    if (!text) return -1;
    int64_t handle = y_allocate_host_handle(0);
    if (handle < 0) {
        free(text);
        return -1;
    }
    unsigned char *bytes = (unsigned char *)(text + 1);
    bytes[length] = 0;
    if (text_count / 2 >= bucket_count && bucket_count <= SIZE_MAX / 2) {
        resize_text_buckets(bucket_count * 2);
    }
    YOwnedText **bucket = &text_buckets()[text_bucket(handle, bucket_count)];
    *text = (YOwnedText){.handle = handle, .view = {bytes, length, characters}};
    Y_TEXT_NEXT(text) = *bucket;
    *bucket = text;
#ifdef YC_DEBUG_OWNED_TEXT
    text->next = y_debug_owned_texts;
    if (y_debug_owned_texts) y_debug_owned_texts->previous = text;
    y_debug_owned_texts = text;
#endif
    ++text_count;
    *destination = bytes;
    return handle;
}

int64_t y_owned_text_join(YTextView left, YTextView right) {
    if (left.bytes > SIZE_MAX - right.bytes) return -1;
    unsigned char *bytes;
    int64_t owner = y_alloc_owned_text(left.bytes + right.bytes, left.characters + right.characters, &bytes);
    if (owner < 0) return owner;
    if (left.bytes) memcpy(bytes, left.data, left.bytes);
    if (right.bytes) memcpy(bytes + left.bytes, right.data, right.bytes);
    return owner;
}

int64_t y_owned_text_repeat(YTextView text, int64_t count) {
    if (count <= 0 || !text.bytes) return y_owned_text_join((YTextView){0}, (YTextView){0});
    if ((uint64_t)count > Y_MAX_BUFFER_BYTES / text.bytes) return -1;
    size_t length = text.bytes * (size_t)count;
    unsigned char *output;
    int64_t owner = y_alloc_owned_text(length, text.characters * (size_t)count, &output);
    if (owner < 0) return owner;

    memcpy(output, text.data, text.bytes);
    size_t copied = text.bytes;
    while (copied < length) {
        size_t remaining = length - copied;
        size_t size = copied < remaining ? copied : remaining;
        memcpy(output + copied, output, size);
        copied += size;
    }
    return owner;
}

int64_t y_copy_host_text(const YHostChar *value) {
    const YHostChar *cursor = value;
    size_t length = 0, characters = 0;
    unsigned char scratch[4];
    int32_t point;
    while ((point = y_decode_scalar(&cursor)) > 0) {
        size_t width = (size_t)y_encode_utf8(point, scratch);
        if (length > SIZE_MAX - width) return -3;
        length += width;
        ++characters;
    }
    if (point < 0) return -2;

    unsigned char *bytes;
    int64_t owner = y_alloc_owned_text(length, characters, &bytes);
    if (owner < 0) return -3;
    cursor = value;
    while ((point = y_decode_scalar(&cursor)) > 0) bytes += y_encode_utf8(point, bytes);
    return owner;
}

static size_t skip_codepoints(YTextView text, size_t start, size_t count) {
    while (count--) {
        ++start;
        while (start < text.bytes && (text.data[start] & 0xc0) == 0x80) ++start;
    }
    return start;
}

int64_t y_owned_text_slice(YTextView text, int64_t start, int64_t count) {
    if (start < 0 || count < 0 || (uint64_t)start > text.characters || (uint64_t)count > text.characters - start)
        return -2;
    size_t first = skip_codepoints(text, 0, (size_t)start);
    size_t last = skip_codepoints(text, first, (size_t)count);
    YTextView part = {text.data ? text.data + first : NULL, last - first, (size_t)count};
    return y_owned_text_join(part, (YTextView){0});
}

static int64_t clip_text_bound(int64_t bound, int64_t length, int reverse) {
    int64_t lower = reverse ? -1 : 0;
    int64_t upper = reverse ? length - 1 : length;
    if (bound < 0) bound += length;
    if (bound < lower) return lower;
    return bound > upper ? upper : bound;
}

static size_t stride_text_bytes(YTextView text, size_t first, size_t count, size_t stride,
                                int reverse, unsigned char *output) {
    size_t cursor = skip_codepoints(text, 0, first);
    size_t bytes = 0;
    for (size_t index = 0; index < count; ++index) {
        size_t width = skip_codepoints(text, cursor, 1) - cursor;
        if (output) memcpy(output + bytes, text.data + cursor, width);
        bytes += width;
        if (index + 1 == count) break;
        if (reverse) {
            for (size_t point = 0; point < stride; ++point) {
                --cursor;
                while ((text.data[cursor] & 0xc0) == 0x80) --cursor;
            }
        } else {
            cursor = skip_codepoints(text, cursor, stride);
        }
    }
    return bytes;
}

int64_t y_owned_text_stride(YTextView text, int64_t start, int64_t stop, int64_t step, int64_t omitted) {
    if (!step) return -3;
    int64_t length = (int64_t)text.characters;
    int reverse = step < 0;
    start = omitted & 1 ? (reverse ? length - 1 : 0) : clip_text_bound(start, length, reverse);
    stop = omitted & 2 ? (reverse ? -1 : length) : clip_text_bound(stop, length, reverse);
    int64_t distance = reverse ? start - stop : stop - start;
    if (distance <= 0) return y_owned_text_join((YTextView){0}, (YTextView){0});
    if (step == 1) return y_owned_text_slice(text, start, distance);
    uint64_t stride = reverse ? UINT64_C(0) - (uint64_t)step : (uint64_t)step;
    size_t count = (size_t)(1 + (uint64_t)(distance - 1) / stride);
    unsigned char *output;
    size_t length_bytes = stride_text_bytes(text, (size_t)start, count, (size_t)stride, reverse, NULL);
    int64_t owner = y_alloc_owned_text(length_bytes, count, &output);
    if (owner >= 0) stride_text_bytes(text, (size_t)start, count, (size_t)stride, reverse, output);
    return owner;
}

enum { Y_INLINE_STRIP_POINTS = 16, Y_UNICODE_BITMAP_SIZE = 0x110000 / 8 };

typedef struct {
    int whitespace;
    uint32_t points[Y_INLINE_STRIP_POINTS];
    size_t length;
    size_t bitmap_size;
    unsigned char *bitmap;
} YStripSet;

static int strip_set_contains(const YStripSet *set, uint32_t point) {
    if (set->whitespace) return y_unicode_whitespace(point);
    if (set->bitmap) return point / 8 < set->bitmap_size
                          && (set->bitmap[point / 8] & (1u << (point % 8))) != 0;
    for (size_t index = 0; index < set->length; ++index) {
        if (set->points[index] == point) return 1;
    }
    return 0;
}

static int strip_set_init(YStripSet *set, const YTextView *mask) {
    if (!mask) {
        set->whitespace = 1;
        return 1;
    }
    if (mask->characters > Y_INLINE_STRIP_POINTS) {
        set->bitmap_size = mask->bytes == mask->characters ? 128 / 8 : Y_UNICODE_BITMAP_SIZE;
        set->bitmap = calloc(set->bitmap_size, 1);
        if (!set->bitmap) return 0;
    }
    for (size_t offset = 0; offset < mask->bytes;) {
        uint32_t point;
        int width = y_decode_utf8_point(mask->data, offset, mask->bytes, &point);
        if (!width) return 0;
        if (set->bitmap) {
            if (point / 8 >= set->bitmap_size) return 0;
            set->bitmap[point / 8] |= (unsigned char)(1u << (point % 8));
        } else {
            if (set->length == Y_INLINE_STRIP_POINTS) return 0;
            set->points[set->length++] = point;
        }
        offset += (size_t)width;
    }
    return 1;
}

int64_t y_owned_text_strip(YTextView text, int64_t edges, const YTextView *mask) {
    if (edges < 1 || edges > 3) return -2;
    if (!text.bytes || (mask && !mask->bytes)) return y_owned_text_join(text, (YTextView){0});
    YStripSet set = {0};
    if (!strip_set_init(&set, mask)) {
        free(set.bitmap);
        return -1;
    }
    size_t first = 0, last = text.bytes, characters = text.characters;
    while ((edges & 1) && first < last) {
        uint32_t point;
        int width = y_decode_utf8_point(text.data, first, last, &point);
        if (!width || !strip_set_contains(&set, point)) break;
        first += (size_t)width;
        --characters;
    }
    while ((edges & 2) && last > first) {
        size_t previous = last - 1;
        while (previous > first && (text.data[previous] & 0xc0) == 0x80) --previous;
        uint32_t point;
        if (!y_decode_utf8_point(text.data, previous, last, &point) || !strip_set_contains(&set, point)) break;
        last = previous;
        --characters;
    }
    free(set.bitmap);
    YTextView trimmed = {text.data + first, last - first, characters};
    return y_owned_text_join(trimmed, (YTextView){0});
}

int64_t y_owned_text_trim(YTextView text) {
    return y_owned_text_strip(text, 3, NULL);
}

int64_t y_owned_text_decimal(int64_t value) {
    char buffer[21];
    int length = snprintf(buffer, sizeof(buffer), "%" PRId64, value);
    if (length < 0 || length >= (int)sizeof(buffer)) return -1;
    YTextView decimal = {(const unsigned char *)buffer, (size_t)length, (size_t)length};
    return y_owned_text_join(decimal, (YTextView){0});
}

int64_t y_owned_text_from_utf8(const char *data, size_t size) {
    if (size > INT64_MAX || (!data && size)) return -1;
    size_t characters;
    if (!y_count_utf8(data, size, &characters)) return -1;
    YTextView input = {(const unsigned char *)data, size, characters};
    return y_owned_text_join(input, (YTextView){0});
}

int y_owned_text_claim(int64_t owner) {
    YOwnedText *text = *owned_text_slot(owner);
    if (!text || text->closed || text->claimed) return 0;
    text->claimed = 1;
    return 1;
}

int y_owned_text_view(int64_t owner, YTextView *text) {
    YOwnedText *value = *owned_text_slot(owner);
    if (!value || value->closed) return 0;
    *text = value->view;
    return 1;
}

int y_owned_text_pin(int64_t owner, YTextView *text) {
    YOwnedText *value = *owned_text_slot(owner);
    if (!value || value->closed || value->pins == SIZE_MAX) return 0;
    value->pins++;
    *text = value->view;
    return 1;
}

static void free_text(YOwnedText **slot) {
    YOwnedText *value = *slot;
    *slot = Y_TEXT_NEXT(value);
#ifdef YC_DEBUG_OWNED_TEXT
    if (value->previous) value->previous->next = value->next;
    else y_debug_owned_texts = value->next;
    if (value->next) value->next->previous = value->previous;
#endif
    free(value);
    --text_count;
    if (!text_count) resize_text_buckets(Y_INLINE_TEXT_BUCKETS);
    else if (bucket_count > Y_INLINE_TEXT_BUCKETS && text_count <= bucket_count / 8) {
        resize_text_buckets(bucket_count / 2);
    }
}

void y_owned_text_unpin(int64_t owner) {
    YOwnedText **slot = owned_text_slot(owner);
    YOwnedText *value = *slot;
    if (value && value->pins && --value->pins == 0 && value->closed) free_text(slot);
}

void y_owned_text_close(int64_t owner) {
    YOwnedText **slot = owned_text_slot(owner);
    YOwnedText *value = *slot;
    if (!value || value->scoped) return;
    value->closed = 1;
    if (!value->pins) free_text(slot);
}

int y_owned_text_hold(int64_t *scope, int64_t owner) {
    YOwnedText *text = *owned_text_slot(owner);
    if (!text || text->closed || text->claimed) return 0;
    text->claimed = text->scoped = 1;
    text->previous_in_scope = *scope;
    *scope = owner;
    return 1;
}

void y_owned_text_drop(int64_t *scope) {
    int64_t handle = *scope;
    *scope = 0;
    while (handle) {
        YOwnedText *text = *owned_text_slot(handle);
        if (!text || !text->scoped) break;
        int64_t previous = text->previous_in_scope;
        text->scoped = 0;
        y_owned_text_close(handle);
        handle = previous;
    }
}
