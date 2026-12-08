
#include c "transform.h"

extern callback Increment(i32) returns i32;
extern c i32 apply_two(Increment action, i32 value);

int increment(int value) {
    return value + 1;
}

int main() {
    outnum(apply_two(&increment, 10)); out("\n");
    return 0;
}
