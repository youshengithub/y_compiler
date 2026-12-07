
#include <system.y>

int main() {
    int started = monotonic_millis();
    int finished = monotonic_millis();
    outnum(finished >= started);
    out("\n");
    return 0;
}
