
#pragma once
#define FMT_HEADER_ONLY
#include <fmt/format.h>

namespace note_format {
inline std::string count(long long value) {
    return fmt::format("记录 {} 条", value);
}
}
