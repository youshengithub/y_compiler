
#pragma once
#include <cstdint>
#include <optional>

namespace manual {
inline std::optional<std::int32_t> select(std::int32_t value) {
    if (value < 0) {
        return std::nullopt;
    }
    return value;
}
}
