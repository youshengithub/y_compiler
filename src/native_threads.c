#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"

#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0602
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <process.h>
typedef HANDLE ThreadHandle;
typedef DWORD ThreadId;
static SRWLOCK registry = SRWLOCK_INIT;
static CONDITION_VARIABLE changed = CONDITION_VARIABLE_INIT;
static int wait_registry(void) { return SleepConditionVariableSRW(&changed, &registry, INFINITE, 0); }
static void notify_registry(void) { WakeAllConditionVariable(&changed); }
static void lock_registry(void) { AcquireSRWLockExclusive(&registry); }
static void unlock_registry(void) { ReleaseSRWLockExclusive(&registry); }
static ThreadId thread_id(void) { return GetCurrentThreadId(); }
static int equal_thread(ThreadId a, ThreadId b) { return a == b; }
typedef ULONGLONG Deadline;
static void initialize_waiters(void) {}

static int make_deadline(int64_t milliseconds, Deadline *deadline) {
    *deadline = GetTickCount64() + (ULONGLONG)milliseconds;
    return 1;
}

static int wait_until(const Deadline *deadline) {
    ULONGLONG now = GetTickCount64();
    DWORD milliseconds = *deadline > now ? (DWORD)(*deadline - now) : 0;
    if (SleepConditionVariableSRW(&changed, &registry, milliseconds, 0)) return 1;
    return GetLastError() == ERROR_TIMEOUT ? 0 : -1;
}
#else
#include <errno.h>
#include <pthread.h>
#include <time.h>
typedef pthread_t ThreadHandle;
typedef pthread_t ThreadId;
static pthread_mutex_t registry = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed;
static clockid_t condition_clock = CLOCK_REALTIME;
static int condition_ready;
static int wait_registry(void) { return condition_ready && pthread_cond_wait(&changed, &registry) == 0; }
static void notify_registry(void) { if (condition_ready) pthread_cond_broadcast(&changed); }
typedef struct timespec Deadline;

static void initialize_waiters(void) {
    pthread_condattr_t attributes;
    if (pthread_condattr_init(&attributes) != 0) {
        condition_ready = pthread_cond_init(&changed, NULL) == 0;
        return;
    }
    if (pthread_condattr_setclock(&attributes, CLOCK_MONOTONIC) == 0)
        condition_clock = CLOCK_MONOTONIC;
    condition_ready = pthread_cond_init(&changed, &attributes) == 0;
    pthread_condattr_destroy(&attributes);
}

static int make_deadline(int64_t milliseconds, Deadline *deadline) {
    if (!condition_ready || clock_gettime(condition_clock, deadline) != 0) return 0;
    deadline->tv_sec += milliseconds / 1000;
    deadline->tv_nsec += (milliseconds % 1000) * 1000000;
    if (deadline->tv_nsec >= 1000000000) {
        deadline->tv_nsec -= 1000000000;
        ++deadline->tv_sec;
    }
    return 1;
}

static int wait_until(const Deadline *deadline) {
    int status = pthread_cond_timedwait(&changed, &registry, deadline);
    return status == 0 ? 1 : status == ETIMEDOUT ? 0 : -1;
}
static void lock_registry(void) { pthread_mutex_lock(&registry); }
static void unlock_registry(void) { pthread_mutex_unlock(&registry); }
static ThreadId thread_id(void) { return pthread_self(); }
static int equal_thread(ThreadId a, ThreadId b) { return pthread_equal(a, b); }
#endif

static int wait_for_registry_change(const Deadline *deadline) {
    if (deadline) return wait_until(deadline);
    return wait_registry() ? 1 : -1;
}

enum { MAX_TASKS = 32, MAX_RESOURCES = 128 };
enum { Y_MUTEX, Y_ATOMIC, Y_SEMAPHORE, Y_CHANNEL, Y_BARRIER };
typedef struct Resource {
    int64_t handle;
    int64_t value;
    ThreadId owner;
    int kind;
    unsigned waiters;
    int owned;
    int64_t *queue;
    int head;
    int count;
    int sealed;
    int broken;
    uint64_t generation;
} Resource;
typedef struct Task {
    ThreadHandle thread;
    ThreadId thread_id;
    int64_t handle;
    int64_t entry;
    int64_t result;
    int64_t status;
    int joining;
    int done;
    struct Task *waiting_for;
    int64_t memory[Y_MEMORY_SIZE - Y_ETP];
} Task;

static Task *tasks[MAX_TASKS];
static Resource shared[MAX_RESOURCES];
static int64_t next_handle = 1;
static int64_t length;
static YThreadEntry execute;
static _Thread_local Task *current_task;

void y_threads_init(YThreadEntry entry, int64_t instruction_count) {
    initialize_waiters();
    execute = entry;
    length = instruction_count;
}

static void release_owned_mutexes(void) {
    ThreadId self = thread_id();
    lock_registry();
    int released = 0;
    for (size_t i = 0; i < MAX_RESOURCES; ++i) {
        Resource *value = &shared[i];
        if (value->handle && value->kind == Y_MUTEX && value->owned && equal_thread(value->owner, self)) {
            value->owned = 0;
            released = 1;
        }
    }
    if (released) notify_registry();
    unlock_registry();
}

static void run_task(Task *task) {
    current_task = task;
    jmp_buf on_error;
    y_worker_error_target(&on_error);
    if (setjmp(on_error) == 0) {
        task->result = execute(task->memory - Y_ETP, task->entry, 1);
        y_flush_stdout();
        task->status = 0;
    } else {
        task->status = -2;
    }
    y_run_worker_cleanup();
    y_worker_error_target(NULL);
    release_owned_mutexes();
    current_task = NULL;
    lock_registry();
    task->done = 1;
    if (task->joining) notify_registry();
    unlock_registry();
}

#ifdef _WIN32
static unsigned __stdcall thread_run(void *context) {
    run_task(context);
    return 0;
}

static int create_thread(Task *task) {
    unsigned identifier = 0;
    task->thread = (HANDLE)_beginthreadex(NULL, 0, thread_run, task, 0, &identifier);
    task->thread_id = identifier;
    return task->thread != NULL;
}

static int join_thread(Task *task) {
    if (WaitForSingleObject(task->thread, INFINITE) != WAIT_OBJECT_0) return 0;
    CloseHandle(task->thread);
    return 1;
}
#else
static void *thread_run(void *context) {
    run_task(context);
    return NULL;
}

static int create_thread(Task *task) {
    if (pthread_create(&task->thread, NULL, thread_run, task) != 0) return 0;
    task->thread_id = task->thread;
    return 1;
}

static int join_thread(Task *task) {
    return pthread_join(task->thread, NULL) == 0;
}
#endif

static int64_t start_task(const int64_t *memory, int64_t entry, int64_t argument) {
    int64_t stack = memory[Y_ESP];
    if (!execute || entry < 0 || entry >= length || stack < 0 || stack > Y_MEMORY_SIZE - 8) return -1;

    lock_registry();
    size_t slot = 0;
    while (slot < MAX_TASKS && tasks[slot]) ++slot;
    if (slot == MAX_TASKS || next_handle == INT64_MAX) {
        unlock_registry();
        return -1;
    }
    Task *task = malloc(sizeof *task);
    if (!task) {
        unlock_registry();
        return -1;
    }
    task->handle = next_handle++;
    task->entry = entry;
    task->joining = 0;
    task->done = 0;
    task->waiting_for = NULL;
    task->status = -2;
    task->result = 0;
    memset(task->memory, 0, -Y_ETP * sizeof(int64_t));
    int64_t *child = task->memory - Y_ETP;
    memcpy(child, memory, Y_MEMORY_SIZE * sizeof(int64_t));
    int64_t frame = stack + 7;
    memset(child + stack, 0, 7 * sizeof(int64_t));
    child[frame - 7] = stack;
    child[frame - 1] = length;
    child[frame] = argument;
    child[Y_EBP] = frame;
    child[Y_ESP] = frame + 1;
    child[Y_ETP] = frame;

    if (!create_thread(task)) {
        free(task);
        unlock_registry();
        return -1;
    }
    tasks[slot] = task;
    int64_t handle = task->handle;
    unlock_registry();
    return handle;
}

static int64_t wait_for_task(int64_t handle, int64_t *result, int64_t milliseconds) {
    lock_registry();
    size_t slot = 0;
    while (slot < MAX_TASKS && (!tasks[slot] || tasks[slot]->handle != handle)) ++slot;
    Task *task = slot < MAX_TASKS ? tasks[slot] : NULL;
    if (!task || task->joining || equal_thread(task->thread_id, thread_id())) {
        unlock_registry();
        return -1;
    }
    if (milliseconds == 0 && !task->done) {
        unlock_registry();
        return 1;
    }
    Deadline deadline;
    if (milliseconds > 0 && !task->done && !make_deadline(milliseconds, &deadline)) {
        unlock_registry();
        return -1;
    }
    if (current_task) {
        for (Task *target = task; target; target = target->waiting_for) {
            if (target == current_task) {
                unlock_registry();
                return -1;
            }
        }
        current_task->waiting_for = task;
    }
    task->joining = 1;
    while (milliseconds > 0 && !task->done) {
        int status = wait_until(&deadline);
        if (status < 0 || (status == 0 && !task->done)) {
            task->joining = 0;
            if (current_task) current_task->waiting_for = NULL;
            unlock_registry();
            return status < 0 ? -1 : 1;
        }
    }
    unlock_registry();

    int joined = join_thread(task);
    lock_registry();
    if (current_task) current_task->waiting_for = NULL;
    if (!joined) {
        task->joining = 0;
        unlock_registry();
        return -1;
    }
    tasks[slot] = NULL;
    unlock_registry();
    int64_t status = task->status;
    if (status == 0) *result = task->result;
    free(task);
    return status;
}

static int64_t add_resource(int kind, int64_t value, int64_t *queue) {
    for (size_t i = 0; i < MAX_RESOURCES; ++i) {
        Resource *resource = &shared[i];
        if (!resource->handle && next_handle < INT64_MAX) {
            *resource = (Resource){.handle = next_handle++, .value = value, .kind = kind, .queue = queue};
            return resource->handle;
        }
    }
    return -1;
}

static int64_t close_resource(Resource *resource) {
    if (resource->waiters || resource->owned) return -1;
    free(resource->queue);
    resource->handle = 0;
    return 0;
}

static int64_t mutex_call(Resource *resource, int64_t service, const Deadline *deadline) {
    if (service == 70) return close_resource(resource);
    ThreadId self = thread_id();
    if (service == 69) {
        if (!resource->owned || !equal_thread(resource->owner, self)) return -1;
        resource->owned = 0;
        notify_registry();
        return 0;
    }
    if (resource->owned && equal_thread(resource->owner, self)) return -1;
    if (service == 68 && resource->owned) return 0;
    while (resource->owned) {
        ++resource->waiters;
        int waited = wait_for_registry_change(deadline);
        --resource->waiters;
        if (waited < 0) return -1;
        if (waited == 0 && resource->owned) return 0;
    }
    resource->owner = self;
    resource->owned = 1;
    return 1;
}

static int64_t atomic_call(Resource *resource, int64_t *memory, const int64_t *args, int64_t service) {
    if (service == 75) return close_resource(resource);
    if (service == 73) {
        resource->value = args[1];
        return 0;
    }
    int64_t destination = service == 102 ? args[3] : service == 74 ? args[2] : args[1];
    if (destination < 0 || destination >= Y_MEMORY_SIZE) return -1;
    if (service == 102) {
        int64_t observed = resource->value;
        int matched = observed == args[1];
        if (matched) resource->value = args[2];
        memory[destination] = observed;
        return matched;
    }
    if (service == 74) {
        int64_t value;
        if (__builtin_add_overflow(resource->value, args[1], &value)) return -1;
        resource->value = value;
    }
    memory[destination] = resource->value;
    return 0;
}

static int64_t semaphore_call(Resource *resource, int64_t service, const Deadline *deadline) {
    if (service == 80) return close_resource(resource);
    if (service == 79) {
        if (resource->value == INT64_MAX) return -1;
        ++resource->value;
        notify_registry();
        return 0;
    }
    if (service == 78 && !resource->value) return 0;
    while (!resource->value) {
        ++resource->waiters;
        int waited = wait_for_registry_change(deadline);
        --resource->waiters;
        if (waited < 0) return -1;
        if (waited == 0 && !resource->value) return 0;
    }
    --resource->value;
    return 1;
}

static int64_t record_call(Resource *resource, int64_t *memory, const int64_t *args, int64_t service) {
    int64_t start = args[1], count = args[2];
    if (count < 0 || count > Y_MEMORY_SIZE || start < 0 || start > Y_MEMORY_SIZE - count) return -1;
    if (service == 103) {
        if (count < 1 || count > resource->value || memory[start] != count - 1) return -1;
        while (!resource->sealed && resource->count > resource->value - count) {
            ++resource->waiters;
            int waited = wait_for_registry_change(NULL);
            --resource->waiters;
            if (waited < 0) return -1;
        }
        if (resource->sealed) return -1;
        int tail = (resource->head + resource->count) % resource->value;
        for (int64_t i = 0; i < count; ++i) {
            resource->queue[tail] = memory[start + i];
            if (++tail == resource->value) tail = 0;
        }
        resource->count += count;
    } else {
        int64_t destination = args[3];
        if (destination < 0 || destination >= Y_MEMORY_SIZE ||
            (destination >= start && destination < start + count)) return -1;
        if (service == 105) {
            int64_t milliseconds = args[4];
            Deadline limit, *deadline = NULL;
            if (milliseconds < -1 || milliseconds > INT32_MAX) return -1;
            if (milliseconds >= 0) {
                if (!make_deadline(milliseconds, &limit)) return -1;
                deadline = &limit;
            }
            while (!resource->sealed && !resource->count) {
                ++resource->waiters;
                int waited = wait_for_registry_change(deadline);
                --resource->waiters;
                if (waited < 0) return -1;
                if (waited == 0 && !resource->sealed && !resource->count) return -2;
            }
        }
        if (!resource->count) return resource->sealed ? 0 : -2;
        int64_t length = resource->queue[resource->head];
        if (length < 0 || length >= resource->count) return -1;
        if (length > count) return -3;
        if (++resource->head == resource->value) resource->head = 0;
        for (int64_t i = 0; i < length; ++i) {
            memory[start + i] = resource->queue[resource->head];
            if (++resource->head == resource->value) resource->head = 0;
        }
        resource->count -= length + 1;
        memory[destination] = length;
    }
    notify_registry();
    return 1;
}

static int64_t channel_call(Resource *resource, int64_t *memory, const int64_t *args, int64_t service,
                            const Deadline *deadline) {
    if (service == 87) return resource->sealed ? close_resource(resource) : -1;
    if (service == 86) {
        resource->sealed = 1;
        notify_registry();
        return 0;
    }
    int bulk = service == 93 || service == 94;
    int send = service == 82 || service == 83 || service == 90 || service == 93;
    int64_t item = args[1], count = 1;
    if (bulk) {
        int64_t offset = args[2];
        count = args[3];
        if (item < 0 || item > Y_MEMORY_SIZE || offset < 0 || offset > Y_MEMORY_SIZE - item ||
            count < 1 || count > Y_MEMORY_SIZE - item - offset) return -1;
        item += offset;
    } else if (!send && (item < 0 || item >= Y_MEMORY_SIZE)) {
        return -1;
    }

    if (send) {
        if (service == 83 && !resource->sealed && resource->count == resource->value) return 0;
        while (!resource->sealed && resource->count == resource->value) {
            ++resource->waiters;
            int waited = wait_for_registry_change(deadline);
            --resource->waiters;
            if (waited < 0) return -1;
            if (waited == 0 && !resource->sealed && resource->count == resource->value) return 0;
        }
        if (resource->sealed) return -1;
        int64_t free_slots = resource->value - resource->count;
        if (count > free_slots) count = free_slots;
        int tail = (resource->head + resource->count) % resource->value;
        for (int64_t i = 0; i < count; ++i) {
            resource->queue[tail] = bulk ? memory[item + i] : item;
            if (++tail == resource->value) tail = 0;
        }
        resource->count += count;
    } else {
        if ((service == 85 || service == 94) && !resource->sealed && !resource->count) return -2;
        while (!resource->sealed && !resource->count) {
            ++resource->waiters;
            int waited = wait_for_registry_change(deadline);
            --resource->waiters;
            if (waited < 0) return -1;
            if (waited == 0 && !resource->sealed && !resource->count) return -2;
        }
        if (!resource->count) return 0;
        if (count > resource->count) count = resource->count;
        for (int64_t i = 0; i < count; ++i) {
            memory[item + i] = resource->queue[resource->head];
            if (++resource->head == resource->value) resource->head = 0;
        }
        resource->count -= count;
    }
    notify_registry();
    return count;
}

static int64_t barrier_call(Resource *resource, int64_t service, const int64_t *args) {
    if (service == 99) return close_resource(resource);
    if (service == 97) {
        if (resource->waiters) return -1;
        resource->broken = 0;
        return 0;
    }
    if (service == 98) {
        resource->broken = 1;
        resource->count = 0;
        notify_registry();
        return 0;
    }

    int64_t milliseconds = args[1];
    if (milliseconds < -1 || milliseconds > INT32_MAX) return -1;
    if (resource->broken) return -3;
    Deadline deadline;
    if (milliseconds >= 0 && !make_deadline(milliseconds, &deadline)) return -1;
    if (++resource->count == resource->value) {
        resource->count = 0;
        ++resource->generation;
        notify_registry();
        return 1;
    }

    uint64_t generation = resource->generation;
    int status = 0;
    ++resource->waiters;
    while (generation == resource->generation && !resource->broken) {
        int waited = wait_for_registry_change(milliseconds < 0 ? NULL : &deadline);
        if (waited <= 0 && generation == resource->generation && !resource->broken) {
            status = waited < 0 ? -1 : -2;
            resource->broken = 1;
            resource->count = 0;
            notify_registry();
        }
    }
    --resource->waiters;
    if (status) return status;
    return generation == resource->generation ? -3 : 0;
}

static int64_t resource_call(int64_t *memory, const int64_t *args, int64_t service) {
    if (service == 95)
        return args[0] < 1 || args[0] > INT32_MAX ? -1 : add_resource(Y_BARRIER, args[0], NULL);
    if (service == 66) return add_resource(Y_MUTEX, 0, NULL);
    if (service == 71) return add_resource(Y_ATOMIC, args[0], NULL);
    if (service == 76) return args[0] < 0 ? -1 : add_resource(Y_SEMAPHORE, args[0], NULL);
    if (service == 81) {
        if (args[0] < 1 || args[0] > 256) return -1;
        int64_t *queue = malloc((size_t)args[0] * sizeof(*queue));
        if (!queue) return -1;
        int64_t handle = add_resource(Y_CHANNEL, args[0], queue);
        if (handle < 0) free(queue);
        return handle;
    }
    if (args[0] <= 0) return -1;
    for (size_t i = 0; i < MAX_RESOURCES; ++i) {
        Resource *resource = &shared[i];
        if (resource->handle != args[0]) continue;
        if (service == 102)
            return resource->kind == Y_ATOMIC ? atomic_call(resource, memory, args, service) : -1;
        if (service >= 103 && service <= 105)
            return resource->kind == Y_CHANNEL ? record_call(resource, memory, args, service) : -1;
        if (service >= 96)
            return resource->kind == Y_BARRIER ? barrier_call(resource, service, args) : -1;
        int kind = Y_CHANNEL;
        if (service < 71 || service == 88) kind = Y_MUTEX;
        else if (service < 76) kind = Y_ATOMIC;
        else if (service < 81 || service == 89) kind = Y_SEMAPHORE;
        if (resource->kind != kind) return -1;
        Deadline limit, *deadline = NULL;
        if (service >= 88 && service <= 91) {
            int64_t milliseconds = args[service >= 90 ? 2 : 1];
            if (milliseconds < 0 || milliseconds > INT32_MAX || !make_deadline(milliseconds, &limit)) return -1;
            deadline = &limit;
        }
        if (kind == Y_MUTEX) return mutex_call(resource, service, deadline);
        if (kind == Y_ATOMIC) return atomic_call(resource, memory, args, service);
        if (kind == Y_SEMAPHORE) return semaphore_call(resource, service, deadline);
        return channel_call(resource, memory, args, service, deadline);
    }
    return -1;
}

int64_t y_thread_call(int64_t *memory, int64_t service) {
    static const unsigned char arities[] = {2, 2, 0, 1, 1, 1, 1, 1, 2, 2, 3, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 1, 1, 2, 2, 3, 3, 2, 4, 4, 1, 2, 1, 1, 1};
    static const unsigned char extensions[] = {4, 3, 4, 5};
    if ((service < 64 || service > 99) && (service < 102 || service > 105) && service != 109) return -1;
    int64_t frame = memory[Y_EBP];
    int arity = service == 109 ? 3 : service >= 102 ? extensions[service - 102] : arities[service - 64];
    if (frame < 0 || frame > Y_MEMORY_SIZE - arity) return -1;
    const int64_t *args = memory + frame;
    if (service == 64) return start_task(memory, args[0], args[1]);
    if (service == 65 || service == 92 || service == 109) {
        if (args[1] < 0 || args[1] >= Y_MEMORY_SIZE) return -1;
        int64_t milliseconds = service == 65 ? -1 : 0;
        if (service == 109) {
            milliseconds = args[2];
            if (milliseconds < 0 || milliseconds > INT32_MAX) return -1;
        }
        return wait_for_task(args[0], memory + args[1], milliseconds);
    }
    lock_registry();
    int64_t result = resource_call(memory, args, service);
    unlock_registry();
    return result;
}
