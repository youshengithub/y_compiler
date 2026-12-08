
#pragma once
#include <cstdint>

#ifndef REPORT_FACTOR
#define REPORT_FACTOR 2
#endif

namespace manual {
inline std::int32_t scale(std::int32_t value) {
    return value * REPORT_FACTOR;
}
}
