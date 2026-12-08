
#include cpp "samples.hpp"

extern cpp i32 sum3(std_span_in_i32_3 values) as manual::sum3;
extern cpp void add_first(std_span_inout_real_2 values)
    as manual::add_first;

int main() {
    int counts[5] = [1, 2, 3, 4, 5];
    outnum(sum3(slice(counts, 1, 3))); out("\n");

    real pairs[2] = [1.5, 2.25];
    add_first(pairs);
    outnum(pairs[0]); out(" ");
    outnum(pairs[1]); out("\n");
    return 0;
}
