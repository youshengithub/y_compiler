
#include cpp "measure.hpp"
import std.result as result;

extern expected ffi_record_measure_divide_1(c_int value, c_int error);
extern cpp ffi_record_measure_divide_1 ffi_measure_divide(c_int, c_int)
    as measure::divide;

export result::Result<int> share(int total, int count) {
    auto native_result = ffi_measure_divide(total, count);
    if (native_result.present) {
        return result::ok(native_result.value);
    }
    return result::err<int>(native_result.error);
}
