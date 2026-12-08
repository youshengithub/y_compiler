
#include c <stdlib.h>

extern c i32 absolute(i32 value) as abs;

int main() {
    outnum(absolute(-42)); out("\n");
    return 0;
}
