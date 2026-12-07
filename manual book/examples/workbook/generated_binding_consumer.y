
#include "scale_bind.y"
#include "scale_cpp.y"

int main() {
    outnum(ffi_demo_measure_combine_1(ffi_scale_by_three(12), 6));
    out(" ");
    outnum(ffi_demo_measure_combine_2(1.25, 0.75));
    return 0;
}
