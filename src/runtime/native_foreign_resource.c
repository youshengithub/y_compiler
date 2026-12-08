#include "native_foreign_resource.h"
#include "native_runtime.h"

#include <stdlib.h>
#include <string.h>

typedef struct YForeignResource {
    struct YForeignResource *next;
    int64_t handle;
    int64_t parent;
    void *value;
    YForeignResourceRelease release;
    size_t pins;
    int closed;
} YForeignResource;

static _Thread_local YForeignResource *resources;
static _Thread_local int cleanup_registered;

static YForeignResource **resource_slot(int64_t handle) {
    YForeignResource **slot = &resources;
    while (*slot && (*slot)->handle != handle) slot = &(*slot)->next;
    return slot;
}

static void release_resource(YForeignResource **slot) {
    YForeignResource *resource = *slot;
    *slot = resource->next;
    YForeignResourceRelease release = resource->release;
    void *value = resource->value;
    int64_t parent = resource->parent;
    free(resource);
    release(value);
    if (parent) y_resource_unpin(parent);
}

static void cleanup_resources(void) {
    while (resources) {
        if (resources->pins) {
            // A native call may still hold its resource when a worker or process fails.
            YForeignResource *busy = resources;
            resources = busy->next;
            free(busy);
        } else {
            release_resource(&resources);
        }
    }
}

int64_t y_resource_adopt(void *value, YForeignResourceRelease release, int64_t parent) {
    if (!value) return 0;
    if (parent && !y_resource_pin(parent)) {
        release(value);
        return 0;
    }
    if (!cleanup_registered) {
        cleanup_registered = y_in_worker() ? y_register_worker_cleanup(cleanup_resources)
                                           : atexit(cleanup_resources) == 0;
    }
    YForeignResource *entry = cleanup_registered ? malloc(sizeof *entry) : NULL;
    int64_t handle = entry ? y_allocate_host_handle(0) : -1;
    if (handle < 0) {
        free(entry);
        release(value);
        if (parent) y_resource_unpin(parent);
        return 0;
    }
    *entry = (YForeignResource){resources, handle, parent, value, release, 0, 0};
    resources = entry;
    return handle;
}

int64_t y_resource_pin(int64_t handle) {
    if (handle <= 0) return 0;
    YForeignResource *entry = *resource_slot(handle);
    if (!entry || entry->closed || entry->pins == SIZE_MAX) return 0;
    ++entry->pins;
    uint64_t bits = (uintptr_t)entry->value;
    int64_t cell;
    memcpy(&cell, &bits, sizeof cell);
    return cell;
}

void y_resource_unpin(int64_t handle) {
    if (handle <= 0) return;
    YForeignResource **slot = resource_slot(handle);
    YForeignResource *entry = *slot;
    if (entry && entry->pins && --entry->pins == 0 && entry->closed) release_resource(slot);
}

void y_resource_close(int64_t handle) {
    if (handle <= 0) return;
    YForeignResource **slot = resource_slot(handle);
    YForeignResource *entry = *slot;
    if (!entry) return;
    entry->closed = 1;
    if (!entry->pins) release_resource(slot);
}
