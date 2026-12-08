
#pragma once
#include <cstdint>

namespace manual::measure {
inline std::int32_t combine(std::int32_t left, std::int32_t right) {
    return left * 10 + right;
}
inline double combine(double left, double right) {
    return left / right;
}
}
