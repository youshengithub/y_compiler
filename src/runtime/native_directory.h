#ifndef Y_NATIVE_DIRECTORY_H
#define Y_NATIVE_DIRECTORY_H

#include "native_text.h"

int y_directory_peek(int64_t handle, const YHostChar **name, int64_t *kind);
void y_directory_consume(int64_t handle);
YHostChar *y_host_working_directory(void);

#endif
