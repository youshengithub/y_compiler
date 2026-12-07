
#include "checked.h"
#include <limits.h>

int checked_double(int input, int *output) {
    if (!output || input < 0 || input > INT_MAX / 2) return 4;
    *output = input * 2;
    return 0;
}
