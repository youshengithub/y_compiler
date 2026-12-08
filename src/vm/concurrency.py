"""Thread and synchronization services shared by isolated Y VM tasks."""

from collections import deque
from dataclasses import dataclass
from threading import Condition, Thread, current_thread, local

from ..ir import I64_MAX, I64_MIN, MEMORY_SIZE, REGISTERS, SYSTEM_ARITY

MAX_TASKS = 32
MAX_RESOURCES = 128


@dataclass(slots=True)
class Task:
    thread: Thread | None = None
    joining: bool = False
    done: bool = False
    waiting_for: "Task | None" = None
    status: int = -2
    result: int = 0


@dataclass(slots=True)
class SharedResource:
    kind: str
    value: int
    owner: Thread | None = None
    waiters: int = 0
    queue: deque | None = None
    sealed: bool = False
    broken: bool = False
    generation: int = 0
    arrived: int = 0


class ThreadServices:
    def __init__(self, *, inspect=False):
        self.registry = Condition()
        self.next_handle = 1
        self.tasks = {}
        self.shared = {}
        self._debug_waits = {} if inspect else None
        self._wait_context = local() if inspect else None

    def invoke_debug(self, service, owner, text, instructions, observer):
        self._wait_context.observer = observer
        try:
            return self.invoke(service, owner, text, instructions)
        finally:
            del self._wait_context.observer

    def _begin_wait(self, thread, kind, handle, target=None):
        self._debug_waits[thread] = kind, handle, target
        if observer := getattr(self._wait_context, "observer", None):
            observer("waitStart", kind, handle)

    def _end_wait(self, thread):
        waiting = self._debug_waits.pop(thread, None)
        if waiting is not None and (observer := getattr(self._wait_context, "observer", None)):
            observer("waitEnd", *waiting[:2])

    def debug_waits(self):
        if self._debug_waits is None:
            return {}
        with self.registry:
            snapshot = {}
            for thread, (kind, handle, target) in self._debug_waits.items():
                if kind == "mutex":
                    target = self.shared[handle].owner
                snapshot[thread] = kind, handle, target
            return snapshot

    def _wait_for(self, predicate, timeout, kind, handle):
        if self._debug_waits is None:
            return self.registry.wait_for(predicate, timeout)
        if predicate():
            return True
        thread = current_thread()
        self._begin_wait(thread, kind, handle)
        try:
            return self.registry.wait_for(predicate, timeout)
        finally:
            self._end_wait(thread)

    def invoke(self, service, owner, text, instructions):
        memory = owner.memory
        frame = memory[REGISTERS["EBP"]]
        arity = SYSTEM_ARITY[service]
        if not 0 <= frame <= MEMORY_SIZE - arity:
            return -1
        args = memory[frame:frame + arity]
        if service == 64:
            return self._start(owner, text, instructions, *args)
        if service in (65, 92, 109):
            handle, destination = args[:2]
            if not 0 <= destination < MEMORY_SIZE:
                return -1
            if service == 109:
                milliseconds = args[2]
                if not 0 <= milliseconds <= 2_147_483_647:
                    return -1
            else:
                milliseconds = -1 if service == 65 else 0
            return self._join(handle, memory, destination, milliseconds)
        with self.registry:
            return self._resource_call(service, memory, args)

    def _start(self, owner, text, instructions, entry, argument):
        stack = owner.memory[REGISTERS["ESP"]]
        if not 0 <= entry < len(instructions) or not 0 <= stack <= MEMORY_SIZE - 8:
            return -1
        with self.registry:
            if len(self.tasks) == MAX_TASKS or self.next_handle == I64_MAX:
                return -1
            handle = self.next_handle
            self.next_handle += 1
            memory = owner.memory.copy()
            for register in REGISTERS.values():
                memory[register] = 0
            frame = stack + 7
            memory[stack:frame] = [stack, 0, 0, 0, 0, 0, len(instructions)]
            memory[frame] = argument
            memory[REGISTERS["EBP"]] = frame
            memory[REGISTERS["ESP"]] = frame + 1
            memory[REGISTERS["ETP"]] = frame
            memory[REGISTERS["EIP"]] = entry
            task = Task()
            system_handles = owner._get_system_handles()
            task.thread = Thread(target=self._run,
                                 args=(task, handle, owner, memory, text, instructions, system_handles), daemon=True)
            try:
                task.thread.start()
            except RuntimeError:
                return -1
            self.tasks[handle] = task
            return handle

    def _run(self, task, handle, owner, memory, text, instructions, system_handles):
        try:
            runner = owner._new_worker(handle, memory, self, system_handles)
            task.status, task.result = runner._run_worker(text, instructions)
        finally:
            with self.registry:
                current = current_thread()
                released = False
                for resource in self.shared.values():
                    if resource.owner is current:
                        resource.owner = None
                        released = True
                task.done = True
                if released or task.joining:
                    self.registry.notify_all()

    def _join(self, handle, memory, destination, milliseconds):
        with self.registry:
            task = self.tasks.get(handle)
            current = current_thread()
            if task is None or task.joining or task.thread is current:
                return -1
            if milliseconds == 0 and not task.done:
                return 1
            owner = next((entry for entry in self.tasks.values() if entry.thread is current), None)
            if owner is not None:
                target = task
                while target is not None:
                    if target is owner:
                        return -1
                    target = target.waiting_for
                owner.waiting_for = task
            task.joining = True
            tracked = self._debug_waits is not None and not task.done
            if tracked:
                self._begin_wait(current, "join", handle, task.thread)
            if milliseconds > 0 and not self.registry.wait_for(lambda: task.done, milliseconds / 1000):
                if tracked:
                    self._end_wait(current)
                task.joining = False
                if owner is not None:
                    owner.waiting_for = None
                return 1
        task.thread.join()
        with self.registry:
            if tracked:
                self._end_wait(current)
            if owner is not None:
                owner.waiting_for = None
            del self.tasks[handle]
        if task.status == 0:
            memory[destination] = task.result
        return task.status

    def _add_resource(self, kind, value, queue=None):
        if len(self.shared) == MAX_RESOURCES or self.next_handle == I64_MAX:
            return -1
        handle = self.next_handle
        self.next_handle += 1
        self.shared[handle] = SharedResource(kind, value, queue=queue)
        return handle

    def _resource_call(self, service, memory, args):
        if service == 95:
            return self._add_resource("barrier", args[0]) if 1 <= args[0] <= 2_147_483_647 else -1
        if service == 66:
            return self._add_resource("mutex", 0)
        if service == 71:
            return self._add_resource("atomic", args[0])
        if service == 76:
            return self._add_resource("semaphore", args[0]) if args[0] >= 0 else -1
        if service == 81:
            return self._add_resource("channel", args[0], deque()) if 1 <= args[0] <= 256 else -1
        handle = args[0]
        resource = self.shared.get(handle)
        kind = ("channel" if service in (103, 104, 105) else "atomic" if service == 102
                else "barrier" if service >= 96
                else "mutex" if service < 71 or service == 88 else "atomic" if service < 76
                else "semaphore" if service < 81 or service == 89 else "channel")
        if resource is None or resource.kind != kind:
            return -1
        if service in (70, 75, 80, 87, 99):
            if resource.waiters or resource.owner is not None or (service == 87 and not resource.sealed):
                return -1
            del self.shared[handle]
            return 0
        timeout = None
        if 88 <= service <= 91:
            milliseconds = args[-1]
            if not 0 <= milliseconds <= 2_147_483_647:
                return -1
            timeout = milliseconds / 1000
        if kind == "barrier":
            return self._barrier_call(service, resource, args)
        if kind == "mutex":
            return self._mutex_call(service, handle, resource, timeout)
        if kind == "atomic":
            if service == 73:
                resource.value = args[1]
                return 0
            destination = args[-1]
            if not 0 <= destination < MEMORY_SIZE:
                return -1
            if service == 102:
                observed = resource.value
                matched = observed == args[1]
                if matched:
                    resource.value = args[2]
                memory[destination] = observed
                return int(matched)
            if service == 74:
                value = resource.value + args[1]
                if not I64_MIN <= value <= I64_MAX:
                    return -1
                resource.value = value
            memory[destination] = resource.value
            return 0
        if kind == "semaphore":
            return self._semaphore_call(service, handle, resource, timeout)
        if service in (103, 104, 105):
            return self._record_call(service, resource, memory, args)
        return self._channel_call(service, resource, memory, args, timeout)

    def _record_call(self, service, resource, memory, args):
        handle, start, count, *result = args
        if not 0 <= count <= MEMORY_SIZE or not 0 <= start <= MEMORY_SIZE - count:
            return -1
        if service == 103:
            if not 1 <= count <= resource.value or memory[start] != count - 1:
                return -1
            resource.waiters += 1
            try:
                self._wait_for(lambda: resource.sealed or len(resource.queue) <= resource.value - count,
                               None, "channelSend", handle)
            finally:
                resource.waiters -= 1
            if resource.sealed:
                return -1
            resource.queue.extend(memory[start:start+count])
            self.registry.notify_all()
            return 1

        destination = result[0]
        if not 0 <= destination < MEMORY_SIZE or start <= destination < start + count:
            return -1
        if service == 105:
            millis = result[1]
            if not -1 <= millis <= 2_147_483_647:
                return -1
            resource.waiters += 1
            try:
                if not self._wait_for(lambda: resource.sealed or bool(resource.queue),
                                      None if millis == -1 else millis / 1000, "channelReceive", handle):
                    return -2
            finally:
                resource.waiters -= 1
        if not resource.queue:
            return 0 if resource.sealed else -2
        length = resource.queue[0]
        if not 0 <= length < len(resource.queue):
            return -1
        if length > count:
            return -3
        resource.queue.popleft()
        memory[start:start + length] = [resource.queue.popleft() for _ in range(length)]
        memory[destination] = length
        self.registry.notify_all()
        return 1

    def _barrier_call(self, service, resource, args):
        if service == 97:
            if resource.waiters:
                return -1
            resource.broken = False
            return 0
        if service == 98:
            resource.broken = True
            resource.arrived = 0
            self.registry.notify_all()
            return 0

        milliseconds = args[1]
        if not -1 <= milliseconds <= 2_147_483_647:
            return -1
        if resource.broken:
            return -3
        resource.arrived += 1
        if resource.arrived == resource.value:
            resource.arrived = 0
            resource.generation += 1
            self.registry.notify_all()
            return 1

        generation = resource.generation
        timeout = None if milliseconds < 0 else milliseconds / 1000
        resource.waiters += 1
        try:
            if not self._wait_for(lambda: generation != resource.generation or resource.broken,
                                  timeout, "barrier", args[0]):
                resource.broken = True
                resource.arrived = 0
                self.registry.notify_all()
                return -2
        finally:
            resource.waiters -= 1
        return -3 if generation == resource.generation else 0

    def _mutex_call(self, service, handle, resource, timeout):
        current = current_thread()
        if service == 69:
            if resource.owner is not current:
                return -1
            resource.owner = None
            self.registry.notify_all()
            return 0
        if resource.owner is current:
            return -1
        if service == 68 and resource.owner is not None:
            return 0
        resource.waiters += 1
        try:
            if not self._wait_for(lambda: resource.owner is None, timeout, "mutex", handle):
                return 0
        finally:
            resource.waiters -= 1
        resource.owner = current
        return 1

    def _semaphore_call(self, service, handle, resource, timeout):
        if service == 79:
            if resource.value == I64_MAX:
                return -1
            resource.value += 1
            self.registry.notify_all()
            return 0
        if service == 78 and resource.value == 0:
            return 0
        resource.waiters += 1
        try:
            if not self._wait_for(lambda: resource.value > 0, timeout, "semaphore", handle):
                return 0
        finally:
            resource.waiters -= 1
        resource.value -= 1
        return 1


    def _channel_call(self, service, resource, memory, args, timeout):
        queue = resource.queue
        if service == 86:
            resource.sealed = True
            self.registry.notify_all()
            return 0

        bulk = service in (93, 94)
        send = service in (82, 83, 90, 93)
        item, count = args[1], 1
        if bulk:
            offset, count = args[2:]
            if not (0 <= item <= MEMORY_SIZE and 0 <= offset <= MEMORY_SIZE - item
                    and 1 <= count <= MEMORY_SIZE - item - offset):
                return -1
            item += offset
        elif not send and not 0 <= item < MEMORY_SIZE:
            return -1
        if send:
            if service == 83 and not resource.sealed and len(queue) == resource.value:
                return 0
            resource.waiters += 1
            try:
                if not self._wait_for(lambda: resource.sealed or len(queue) < resource.value,
                                      timeout, "channelSend", args[0]):
                    return 0
            finally:
                resource.waiters -= 1
            if resource.sealed:
                return -1
            if bulk:
                count = min(count, resource.value - len(queue))
                queue.extend(memory[item:item + count])
            else:
                queue.append(item)
        else:
            if service in (85, 94) and not resource.sealed and not queue:
                return -2
            resource.waiters += 1
            try:
                if not self._wait_for(lambda: resource.sealed or bool(queue), timeout, "channelReceive", args[0]):
                    return -2
            finally:
                resource.waiters -= 1
            if not queue:
                return 0
            if bulk:
                count = min(count, len(queue))
                memory[item:item + count] = [queue.popleft() for _ in range(count)]
            else:
                memory[item] = queue.popleft()
        self.registry.notify_all()
        return count
