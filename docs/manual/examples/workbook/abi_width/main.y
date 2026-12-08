
#include c "platform.h"

extern c c_int long_bits();

int main() {
    outnum(long_bits()); out("\n");
    return 0;
}
