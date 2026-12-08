
#include c "measure.h"
extern c i32 half(i32 value) as measure_half;

int main() {
    outnum(half(84)); out(" ");
    outnum(half(-7)); out("\n");
    return 0;
}
