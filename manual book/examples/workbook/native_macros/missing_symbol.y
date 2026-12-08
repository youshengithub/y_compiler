
#include cpp "settings.hpp"
extern cpp i32 unavailable(i32 value) as manual::unavailable;

int main() {
    outnum(unavailable(7));
    return 0;
}
