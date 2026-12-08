
#include cpp "format_notes.hpp"
import std.result as result;
import std.text as strings;

extern cpp owned_std_string ffi_note_format_count(llong)
    as note_format::count;

export result::Result<strings::OwnedText> count(int value) {
    return strings::adopt(ffi_note_format_count(value));
}
