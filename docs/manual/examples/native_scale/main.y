#include c "scale.h"
#include cpp "scale.hpp"
import std.io as io;
import std.result as result;

extern c i32 scale_by_three(i32 value);
extern cpp i32 demo::measure::combine(i32 left, i32 right);
extern cpp real demo::measure::combine(real left, real right);

result::Status main() {
    auto total = demo::measure::combine(scale_by_three(12), 6);
    auto ratio = demo::measure::combine(left=1.25, right=0.75);
    io::print_format("C/C++: {total}, {ratio}\n", total=total, ratio=ratio)?;
    return result::success();
}
