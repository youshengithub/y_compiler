
#include "platform.h"
#include <limits.h>

int long_bits(void) {
    return (int)(sizeof(long) * CHAR_BIT);
}
