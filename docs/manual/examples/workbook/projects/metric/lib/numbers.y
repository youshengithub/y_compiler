
#include <constants.y>

int factor() {
    return MULTIPLIER;
}

export int score(int count) {
    return count * factor();
}
