"""Run an isolated Windows test step and bound inherited stream handles."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
import ctypes
from ctypes.wintypes import BOOL, DWORD, HANDLE, LONG
import subprocess
from time import monotonic


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_create_suspended = 0x0004
_snapshot_threads = 0x0004
_process_job_access = 0x0101  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
_thread_suspend_resume = 0x0002
_extended_job_limits = 9  # JobObjectExtendedLimitInformation
_kill_on_job_close = 0x2000
_invalid_handle = ctypes.c_void_p(-1).value
_resume_failed = 0xffffffff


class _ThreadEntry(ctypes.Structure):
    _fields_ = [
        ("size", DWORD), ("usage", DWORD), ("thread_id", DWORD), ("process_id", DWORD),
        ("base_priority", LONG), ("delta_priority", LONG), ("flags", DWORD),
    ]


class _BasicJobLimits(ctypes.Structure):
    _fields_ = [
        ("process_time_limit", ctypes.c_longlong), ("job_time_limit", ctypes.c_longlong),
        ("flags", DWORD), ("minimum_working_set", ctypes.c_size_t), ("maximum_working_set", ctypes.c_size_t),
        ("active_process_limit", DWORD), ("affinity", ctypes.c_size_t), ("priority", DWORD), ("scheduling", DWORD),
    ]


class _JobLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicJobLimits), ("io_counters", ctypes.c_ulonglong * 6),
        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


def _api(name, args, result=BOOL):
    function = getattr(_kernel, name)
    function.argtypes = args
    function.restype = result
    return function


_create_job = _api("CreateJobObjectW", (ctypes.c_void_p, ctypes.c_wchar_p), HANDLE)
_set_job = _api("SetInformationJobObject", (HANDLE, DWORD, ctypes.POINTER(_JobLimits), DWORD))
_assign_job = _api("AssignProcessToJobObject", (HANDLE, HANDLE))
_open_process = _api("OpenProcess", (DWORD, BOOL, DWORD), HANDLE)
_take_snapshot = _api("CreateToolhelp32Snapshot", (DWORD, DWORD), HANDLE)
_first_thread = _api("Thread32First", (HANDLE, ctypes.POINTER(_ThreadEntry)))
_next_thread = _api("Thread32Next", (HANDLE, ctypes.POINTER(_ThreadEntry)))
_open_thread = _api("OpenThread", (DWORD, BOOL, DWORD), HANDLE)
_resume_thread = _api("ResumeThread", (HANDLE,), DWORD)
_close_handle = _api("CloseHandle", (HANDLE,))


def _checked(value):
    if not value or value == _invalid_handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


@contextmanager
def _owned_handle(handle):
    handle = _checked(handle)
    try:
        yield handle
    finally:
        _close_handle(handle)


def _resume(process_id):
    # Popen closes the initial thread handle. The child is still suspended,
    # so its initial thread has not run yet or created other threads.
    with _owned_handle(_take_snapshot(_snapshot_threads, 0)) as snapshot:
        entry = _ThreadEntry(size=ctypes.sizeof(_ThreadEntry))
        available = _first_thread(snapshot, ctypes.byref(entry))
        while available:
            if entry.process_id == process_id:
                with _owned_handle(_open_thread(_thread_suspend_resume, False, entry.thread_id)) as thread:
                    if _resume_thread(thread) == _resume_failed:
                        raise ctypes.WinError(ctypes.get_last_error())
                    return
            available = _next_thread(snapshot, ctypes.byref(entry))
    raise OSError(f"could not locate the initial thread of test process {process_id}")


def _time_left(arguments, timeout, deadline, cancelled):
    if cancelled is not None and cancelled.is_set():
        raise KeyboardInterrupt
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(arguments, timeout)
    return remaining


def _wait_for_output(captured, arguments, timeout, deadline, cancelled):
    while True:
        remaining = _time_left(arguments, timeout, deadline, cancelled)
        try:
            return captured.result(timeout=min(0.1, remaining))
        except TimeoutError:
            if captured.done():
                return captured.result()


def run_test_step(arguments, *, cwd, stdin, timeout, cancelled):
    deadline = monotonic() + timeout
    input_data = None if stdin is subprocess.DEVNULL else stdin
    input_stream = subprocess.DEVNULL if stdin is subprocess.DEVNULL else subprocess.PIPE
    with ExitStack() as job_lifetime:
        job = job_lifetime.enter_context(_owned_handle(_create_job(None, None)))
        limits = _JobLimits()
        limits.basic.flags = _kill_on_job_close
        _checked(_set_job(job, _extended_job_limits, ctypes.byref(limits), ctypes.sizeof(limits)))
        _time_left(arguments, timeout, deadline, cancelled)
        # A child can start descendants as soon as it runs. Attach it to the
        # job while suspended, then release it to execute the test command.
        with subprocess.Popen(
            arguments, cwd=cwd, stdin=input_stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=_create_suspended | subprocess.CREATE_NEW_PROCESS_GROUP,
        ) as process:
            try:
                with _owned_handle(_open_process(_process_job_access, False, process.pid)) as handle:
                    _checked(_assign_job(job, handle))
                _time_left(arguments, timeout, deadline, cancelled)
                _resume(process.pid)
            except BaseException:
                process.kill()
                raise
            # Python 3.11 can block writing stdin to a child that ignores it,
            # even with communicate(timeout=...). Keep communication off the
            # deadline thread and stop the job before waiting for its streams.
            with ThreadPoolExecutor(max_workers=1) as reader:
                captured = None
                try:
                    captured = reader.submit(process.communicate, input_data)
                    output, errors = _wait_for_output(captured, arguments, timeout, deadline, cancelled)
                except BaseException as error:
                    job_lifetime.close()
                    if isinstance(error, subprocess.TimeoutExpired) and captured is not None:
                        with suppress(OSError):
                            error.output, error.stderr = captured.result()
                    raise
            return subprocess.CompletedProcess(arguments, process.returncode, output, errors)
