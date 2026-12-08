
#include "settings.y"
#include "settings.y"

#if ITEMS_PER_UNIT >= 6
int layout_value() { return 42; }
#else
int layout_value() { return 0; }
#endif

int main() {
    outnum(calculate(7)); out(" ");
    outnum(layout_value()); out("\n");
    return 0;
}
