
#pragma once
#include <cstdint>

namespace manual {
struct Point {
    double x;
    std::int32_t id;
};

inline Point locate(std::int32_t id) {
    return Point{id + 0.25, id};
}
}
