
#include cpp "measure.hpp"

extern cpp i32 manual::measure::combine(i32 left, i32 right);
extern cpp real manual::measure::combine(real left, real right);

int main() {
    outnum(manual::measure::combine(right=2, left=4)); out("\n");
    outnum(manual::measure::combine(5.0, 2.0)); out("\n");
    return 0;
}
