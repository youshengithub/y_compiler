
#include cpp "samples.hpp"

extern cpp i32 sum3(std_span_in_i32_3 values) as manual::sum3;

int main() {
    int values[2] = [1, 2];
    outnum(sum3(values));
    return 0;
}
