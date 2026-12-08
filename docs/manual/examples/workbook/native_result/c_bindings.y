
#include c "checked.h"
import std.result as result;

extern c c_int ffi_checked_double(c_int, out_c_int) as checked_double;

export result::Result<int> twice(int input) {
    int native_output;
    auto native_status = ffi_checked_double(input, &native_output);
    if (native_status != 0) { return result::err<int>(native_status); }
    return result::ok(native_output);
}
