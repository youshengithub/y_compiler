#include <stdint.h>

#ifdef _WIN32
__declspec(dllexport)
#endif
int32_t add_five(int32_t value) {
    return value + 5;
}
