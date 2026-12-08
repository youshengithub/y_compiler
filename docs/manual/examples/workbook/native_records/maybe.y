
#include cpp "maybe.hpp"

extern optional OptionalId(i32);
extern cpp OptionalId choose(i32 value) as manual::select;

int main() {
    auto absent = choose(-1);
    auto zero = choose(0);
    outnum(absent.present); out(" ");
    outnum(zero.present); out(" ");
    outnum(zero.value); out("\n");
    return 0;
}
