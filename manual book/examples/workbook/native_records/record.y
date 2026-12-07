
#include cpp "points.hpp"

extern record value Point(real x, i32 id) as manual::Point;
extern cpp Point locate(i32 id) as manual::locate;

int main() {
    auto point = locate(4);
    outnum(point.x); out(" ");
    outnum(point.id); out("\n");
    return 0;
}
