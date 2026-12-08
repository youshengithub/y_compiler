#ifndef Y_NATIVE_FOREIGN_RESOURCE_H
#define Y_NATIVE_FOREIGN_RESOURCE_H

#include <stdint.h>

typedef void (*YForeignResourceRelease)(void *);

int64_t y_resource_adopt(void *value, YForeignResourceRelease release, int64_t parent);
int64_t y_resource_pin(int64_t handle);
void y_resource_unpin(int64_t handle);
void y_resource_close(int64_t handle);

#endif
