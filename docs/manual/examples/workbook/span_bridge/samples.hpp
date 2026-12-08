
#pragma once
#include <cstdint>
#include <span>

namespace manual {
inline std::int32_t sum3(std::span<const std::int32_t, 3> values) {
    return values[0] + values[1] + values[2];
}
inline void add_first(std::span<double, 2> values) {
    values[1] += values[0];
}
}
