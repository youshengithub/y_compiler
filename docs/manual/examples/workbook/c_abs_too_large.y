
#include c <stdlib.h>

extern c i32 absolute(i32 value) as abs;

int main() {
    int value = 2147483648;
    outnum(absolute(value));
    return 0;
}
