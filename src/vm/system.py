"""Host services exposed by HOST in the reference VM."""

from itertools import chain, count
import os
import select as socket_select
import stat
from select import select
from struct import pack, unpack_from
import sys
import tempfile
from threading import Lock
import time
from zlib import crc32

from ..artifacts import replace_output
from ..ir import GUI_SERVICES, I64_MAX, I64_MIN, MEMORY_SIZE, NETWORK_SERVICES, REGISTERS, SYSTEM_ARITY


_TCP_STREAM, _TCP_LISTENER, _UDP = range(3)
_MAX_DATAGRAM = 65_535
_NET_READ, _NET_WRITE = 1, 2
_NET_WAIT_SLOTS = 64
_MAX_BUFFER_BYTES = 256 * 1024 * 1024
(_BUFFER_OPEN, _BUFFER_CLOSE, _BUFFER_SIZE, _BUFFER_RESIZE,
 _BUFFER_READ, _BUFFER_WRITE, _BUFFER_APPEND, _BUFFER_CRC32, _BUFFER_APPEND_BUFFER,
 _BUFFER_CRC32_UPDATE, _BUFFER_READ_CELLS, _BUFFER_WRITE_CELLS, _BUFFER_APPEND_CELLS, _BUFFER_COPY,
 _BUFFER_CLAIM) = range(1, 16)


def _valid_text_path(path):
    return 1 <= len(path) <= 4096 and "\0" not in path


def _windows_file(handle, flags, mode):
    import _winapi
    import msvcrt

    try:
        fd = msvcrt.open_osfhandle(handle, flags | os.O_BINARY)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise
    try:
        return os.fdopen(fd, mode)
    except BaseException:
        os.close(fd)
        raise


def _open_append_file(path):
    if sys.platform != "win32":
        return open(path, "ab")

    import _winapi

    # Append-only access makes the kernel choose EOF for each write.
    append_data, read_attributes = 0x0004, 0x0080
    share_read, share_write, share_delete = 1, 2, 4
    open_always, normal_attributes = 4, 0x0080
    handle = _winapi.CreateFile(path, append_data | read_attributes, share_read | share_write | share_delete,
                               0, open_always, normal_attributes, 0)
    file = _windows_file(handle, os.O_WRONLY, "wb")
    try:
        if file.seekable():
            file.seek(0, os.SEEK_END)
        return file
    except BaseException:
        file.close()
        raise


def _open_regular_file(path):
    if sys.platform != "win32":
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("not a regular file")
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise

    import _winapi
    import ctypes
    from ctypes import wintypes

    # Check the opened object itself so a final symlink cannot redirect the read.
    open_reparse_point = 0x00200000
    file_attribute_tag_info = 9
    share_read, share_write, share_delete = 1, 2, 4
    handle = _winapi.CreateFile(
        path, _winapi.GENERIC_READ, share_read | share_write | share_delete,
        0, _winapi.OPEN_EXISTING, open_reparse_point, 0,
    )
    try:
        if _winapi.GetFileType(handle) != _winapi.FILE_TYPE_DISK:
            raise ValueError("not a disk file")
        query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
        query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        query.restype = wintypes.BOOL
        info = (wintypes.DWORD * 2)()
        if not query(handle, file_attribute_tag_info, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info[0] & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("not a regular file")
    except BaseException:
        _winapi.CloseHandle(handle)
        raise
    return _windows_file(handle, os.O_RDONLY, "rb")


class _ByteBuffer:
    def __init__(self, capacity):
        self.data = bytearray(capacity)
        self.size = 0
        self.claimed = False

    def reserve(self, required):
        if required > len(self.data):
            capacity = max(required, min(_MAX_BUFFER_BYTES, max(256, 2 * len(self.data))))
            self.data.extend(bytearray(capacity - len(self.data)))

    def close(self):
        self.data.clear()
        self.size = 0


class SystemHandles:
    def __init__(self):
        self._files = count(1, 2)
        self._sockets = count(2, 2)
        self._lock = Lock()

    def claim(self, *, network=False):
        with self._lock:
            handle = next(self._sockets if network else self._files)
        if handle > I64_MAX - 2:
            raise OverflowError("host service handles exhausted")
        return handle

    def allocate(self, resource, *, network=False):
        try:
            return self.claim(network=network)
        except OverflowError:
            resource.close()
            raise


class SystemServices:
    def __init__(self, arguments=(), *, worker=False, system_handles=None, find_byte_literal=None):
        self.worker = worker
        self.arguments = tuple(arguments)
        self.files = {}
        self.directories = {}
        self.buffers = {}
        self.find_byte_literal = find_byte_literal
        self.system_handles = SystemHandles() if system_handles is None else system_handles
        self.sockets = {}
        self.http_responses = {}
        self.gui = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.gui is not None:
            self.gui.close()
        for resource in chain(self.files.values(), (entry[0] for entry in self.sockets.values()),
                              (entry[0] for entry in self.directories.values()), self.buffers.values(), self.http_responses.values()):
            try:
                resource.close()
            except OSError:
                pass
        self.files.clear()
        self.directories.clear()
        self.sockets.clear()
        self.buffers.clear()
        self.http_responses.clear()

    def invoke(self, number, memory):
        if self.worker and number in GUI_SERVICES:
            return -1
        if number == 16:
            return os.getpid()
        if number == 17:
            return time.time_ns() // 1_000_000
        if number == 18:
            return time.perf_counter_ns() // 1_000_000
        if number == 21:
            return {"win32": 1, "linux": 2}.get(sys.platform, 0)
        if number == 22:
            return len(self.arguments)
        frame = memory[REGISTERS["EBP"]]
        arity = SYSTEM_ARITY[number]
        if not 0 <= frame <= MEMORY_SIZE - arity:
            return -3 if number == 8 else -1
        args = memory[frame:frame + arity]
        try:
            if number == 19:
                return self._environment(memory, args)
            if number == 23:
                index, destination, capacity = args
                value = self.arguments[index] if 0 <= index < len(self.arguments) else None
                return self._store_text(memory, destination, capacity, value)
            if number == 20:
                duration = args[0]
                if not 0 <= duration <= 2_147_483_647:
                    return -1
                time.sleep(duration / 1000)
                return 0
            if number == 24:
                return self._is_terminal(args[0])
            if number == 25:
                return self._store_text(memory, *args, os.getcwd())
            if number == 117:
                return -1
            if number in (118, 120, 121):
                try:
                    if number == 118:
                        return self._buffer_call(memory, args)
                    if number == 120:
                        return self._buffer_file_call(args)
                    return self._buffer_socket_call(args)
                except MemoryError:
                    return -1
            if number in GUI_SERVICES:
                if self.gui is None:
                    from .gui import GuiServices
                    self.gui = GuiServices()
                return self.gui.invoke(number, memory, args)
            if number in (29, 30):
                path = self._path(memory, *args[:2])
                if number == 29:
                    os.unlink(path)
                else:
                    replace_output(path, self._path(memory, *args[2:]))
                return 0
            if number == 31:
                return self._file_info(memory, args)
            if number in NETWORK_SERVICES:
                return self._socket_call(number, memory, args)
            if 11 <= number <= 15:
                return self._directory_call(number, memory, args)
            return self._file_call(number, memory, args)
        except (OSError, ValueError, OverflowError):
            return -1

    def byte_span(self, handle, offset, count):
        if handle < 0:
            data = self.find_byte_literal(handle) if self.find_byte_literal is not None else None
            if data is not None and count >= 0 and 0 <= offset <= len(data) - count:
                return memoryview(data)[offset:offset + count]
        elif (buffer := self.buffers.get(handle)) is not None and count >= 0 and 0 <= offset <= buffer.size - count:
            return memoryview(buffer.data)[offset:offset + count]
        return None

    def _literal_buffer_call(self, memory, operation, handle, offset, address, count):
        data = self.find_byte_literal(handle) if self.find_byte_literal is not None else None
        if data is None:
            return -1
        if operation == _BUFFER_SIZE:
            return len(data)
        if count < 0 or not 0 <= offset <= len(data) - count:
            return -1
        view = memoryview(data)[offset:offset + count]
        if operation == _BUFFER_CRC32:
            return crc32(view)
        if operation == _BUFFER_CRC32_UPDATE and 0 <= address <= 0xFFFF_FFFF:
            return crc32(view, address ^ 0xFFFF_FFFF) ^ 0xFFFF_FFFF
        if operation == _BUFFER_READ and 0 <= address <= len(memory) - count:
            memory[address:address + count] = view
            return count
        return -1

    def _buffer_call(self, memory, args):
        operation, handle, offset, address, count = args
        if operation == _BUFFER_OPEN:
            if not 0 <= count <= _MAX_BUFFER_BYTES:
                return -1
            buffer = _ByteBuffer(count)
            handle = self.system_handles.allocate(buffer)
            self.buffers[handle] = buffer
            return handle
        if operation == _BUFFER_COPY:
            if handle <= 0 or not 0 <= address <= len(memory) - 2:
                return -1
            source = self.byte_span(memory[address], memory[address + 1], count)
            destination = self.byte_span(handle, offset, count)
            if source is None or destination is None:
                return -1
            destination[:] = source
            return count
        if handle < 0:
            return self._literal_buffer_call(memory, operation, handle, offset, address, count)

        buffer = self.buffers.get(handle)
        if buffer is None:
            return -1
        if operation == _BUFFER_CLAIM:
            if buffer.claimed:
                return -1
            buffer.claimed = True
            return buffer.size
        if operation == _BUFFER_CLOSE:
            del self.buffers[handle]
            buffer.close()
            return 0
        if operation == _BUFFER_SIZE:
            return buffer.size
        if operation == _BUFFER_CRC32:
            if count < 0 or not 0 <= offset <= buffer.size - count:
                return -1
            return crc32(memoryview(buffer.data)[offset:offset + count])
        if operation == _BUFFER_CRC32_UPDATE:
            if count < 0 or not 0 <= offset <= buffer.size - count or not 0 <= address <= 0xFFFF_FFFF:
                return -1
            data = memoryview(buffer.data)[offset:offset + count]
            return crc32(data, address ^ 0xFFFF_FFFF) ^ 0xFFFF_FFFF
        if operation == _BUFFER_APPEND_BUFFER:
            source = self.buffers.get(address)
            if (source is None or count < 0 or count > _MAX_BUFFER_BYTES - buffer.size
                    or not 0 <= offset <= source.size - count):
                return -1
            if not count:
                return 0
            end = buffer.size + count
            buffer.reserve(end)
            buffer.data[buffer.size:end] = memoryview(source.data)[offset:offset + count]
            buffer.size = end
            return count
        if operation == _BUFFER_RESIZE:
            if not 0 <= count <= _MAX_BUFFER_BYTES:
                return -1
            if count > buffer.size:
                buffer.reserve(count)
                buffer.data[buffer.size:count] = bytes(count - buffer.size)
            buffer.size = count
            return 0
        if not 0 <= count <= len(memory) or not 0 <= address <= len(memory) - count:
            return -1
        width = 1
        if _BUFFER_READ_CELLS <= operation <= _BUFFER_APPEND_CELLS:
            operation -= _BUFFER_READ_CELLS - _BUFFER_READ
            width = 8
            if buffer.size % width:
                return -1
        if operation not in (_BUFFER_READ, _BUFFER_WRITE, _BUFFER_APPEND):
            return -1
        if operation == _BUFFER_APPEND:
            offset = buffer.size // width
            limit = _MAX_BUFFER_BYTES // width
        else:
            limit = buffer.size // width
        if not 0 <= offset <= limit - count:
            return -1
        if not count:
            return 0

        start = offset * width
        end = start + count * width
        if operation == _BUFFER_READ:
            data = (buffer.data[start:end] if width == 1
                    else unpack_from(f"<{count}q", buffer.data, start))
            memory[address:address + count] = data
        else:
            cells = memory[address:address + count]
            data = bytes(cells) if width == 1 else pack(f"<{count}q", *cells)
            buffer.reserve(end)
            buffer.data[start:end] = data
            if operation == _BUFFER_APPEND:
                buffer.size = end
        return count

    def append_utf8_bytes(self, handle, data):
        buffer = self.buffers.get(handle)
        count = len(data)
        if buffer is None or count > _MAX_BUFFER_BYTES - buffer.size:
            return -1
        end = buffer.size + count
        try:
            buffer.reserve(end)
            buffer.data[buffer.size:end] = data
        except (BufferError, MemoryError, OverflowError):
            return -1
        buffer.size = end
        return count

    def _buffer_file_call(self, args):
        operation, handle, file_handle, offset, count = args
        buffer = self.buffers.get(handle)
        file = self.files.get(file_handle)
        if handle < 0 and operation == 2 and self.find_byte_literal is not None:
            data = self.byte_span(handle, offset, count)
            if data is None or file is None or not file.writable():
                return -1
            sent = file.write(data)
            return sent if sent is not None else -1
        if buffer is None or file is None or count < 0:
            return -1
        if operation == 1:
            if count > _MAX_BUFFER_BYTES - buffer.size or not file.readable():
                return -1
            start = buffer.size
            buffer.reserve(start + count)
            received = file.readinto(memoryview(buffer.data)[start:start + count])
            if received is None:
                return -1
            buffer.size += received
            return received
        if operation == 2:
            if not 0 <= offset <= buffer.size - count or not file.writable():
                return -1
            sent = file.write(memoryview(buffer.data)[offset:offset + count])
            return sent if sent is not None else -1
        if operation == 3:
            if not 0 <= offset <= buffer.size - count or not file.readable():
                return -1
            received = file.readinto(memoryview(buffer.data)[offset:offset + count])
            return received if received is not None else -1
        return -1

    def _buffer_socket_call(self, args):
        operation, handle, socket_handle, option, count = args
        buffer = self.buffers.get(handle)
        entry = self.sockets.get(socket_handle)
        if buffer is None or entry is None or entry[1] != _TCP_STREAM or not 0 <= count <= 65536:
            return -1
        stream, _, read_timeout, write_timeout = entry
        if operation == 1:
            if not -1 <= option <= 2_147_483_647 or count > _MAX_BUFFER_BYTES - buffer.size:
                return -1
            if not count:
                return 0
            timeout = read_timeout if option == -1 else option
            if (option >= 0 or timeout) and not select([stream], [], [], timeout / 1000)[0]:
                return -2
            start = buffer.size
            buffer.reserve(start + count)
            try:
                received = stream.recv_into(memoryview(buffer.data)[start:start + count])
            except BlockingIOError:
                return -2
            buffer.size += received
            return received
        if operation == 2:
            if not 0 <= option <= buffer.size - count:
                return -1
            if not count:
                return 0
            data = memoryview(buffer.data)[option:option + count]
            return self._send_tcp(stream, data, write_timeout)
        return -1

    @staticmethod
    def _send_tcp(stream, data, timeout):
        timed = timeout and stream.getblocking()
        if timed:
            stream.settimeout(timeout / 1000)
        try:
            return stream.send(data)
        except BlockingIOError:
            return -2
        except TimeoutError:
            return -2 if timed else -1
        finally:
            if timed:
                stream.settimeout(None)

    @staticmethod
    def _is_terminal(stream):
        if not 0 <= stream <= 2:
            return -1
        io = (sys.stdin, sys.stdout, sys.stderr)[stream]
        if io is None or not io.isatty():
            return 0
        if sys.platform != "win32":
            return 1
        # CRT isatty also accepts NUL. Check the actual Windows console handle.
        from ctypes import WinDLL, byref, wintypes
        from msvcrt import get_osfhandle

        console_mode = WinDLL("kernel32", use_last_error=True).GetConsoleMode
        console_mode.argtypes = [wintypes.HANDLE, wintypes.LPDWORD]
        console_mode.restype = wintypes.BOOL
        return int(bool(console_mode(get_osfhandle(io.fileno()), byref(wintypes.DWORD()))))

    @staticmethod
    def _environment(memory, args):
        start, length, destination, capacity = args
        if not (1 <= length <= 4096 and 0 <= start <= MEMORY_SIZE - length):
            return -1
        points = memory[start:start + length]
        if any(point == 61 or not 1 <= point <= 0x10FFFF
               or 0xD800 <= point <= 0xDFFF for point in points):
            return -1
        value = os.environ.get("".join(map(chr, points)))
        return SystemServices._store_text(memory, destination, capacity, value)

    @staticmethod
    def _store_text(memory, destination, capacity, value):
        if not (1 <= capacity <= MEMORY_SIZE and 0 <= destination <= MEMORY_SIZE - capacity):
            return -1
        if value is None or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            return -1
        if len(value) >= capacity:
            return -2
        memory[destination:destination + len(value) + 1] = [*map(ord, value), 0]
        return len(value)

    @staticmethod
    def _path(memory, start, length):
        if not (1 <= length <= 4096 and 0 <= start <= MEMORY_SIZE - length):
            raise ValueError("invalid path span")
        points = memory[start:start + length]
        if any(not 1 <= point <= 0x10FFFF or 0xD800 <= point <= 0xDFFF for point in points):
            raise ValueError("invalid path code point")
        return "".join(map(chr, points))

    def _open_directory(self, path):
        iterator = os.scandir(path)
        handle = self.system_handles.allocate(iterator)
        self.directories[handle] = [iterator, None]
        return handle

    def open_directory_text(self, path):
        if not _valid_text_path(path):
            return -1
        try:
            return self._open_directory(path)
        except (OSError, OverflowError, ValueError):
            return -1

    def create_directory_text(self, path):
        if not _valid_text_path(path):
            return -1
        try:
            os.mkdir(path)
            return 1
        except (OSError, OverflowError, ValueError) as error:
            missing = isinstance(error, FileNotFoundError)
        drive, name = os.path.splitdrive(path)
        trimmed = name.rstrip("/\\" if sys.platform == "win32" else "/")
        entry = drive + trimmed if trimmed else path
        try:
            kind = self._entry_kind(os.stat(entry, follow_symlinks=False))
        except (OSError, OverflowError, ValueError):
            return -3 if missing else -1
        return 0 if kind == 2 else -2

    def read_directory_entry(self, handle, copy_name):
        state = self.directories.get(handle)
        if state is None:
            return -1, 0
        try:
            entry = self._peek_directory_entry(state)
        except OSError:
            return -1, 0
        if entry is None:
            return 0, 0
        owner = copy_name(entry.name)
        # An unreadable name will not improve on retry. Allocation failures can.
        if owner != -3:
            state[1] = None
        return owner, self._directory_entry_kind(entry) if owner > 0 else 0

    def _directory_call(self, number, memory, args):
        if number in (11, 14, 15):
            path = self._path(memory, *args)
            if number == 14:
                os.mkdir(path)
                return 0
            if number == 15:
                os.rmdir(path)
                return 0
            return self._open_directory(path)

        handle = args[0]
        state = self.directories.get(handle)
        if state is None:
            return -1
        if number == 13:
            del self.directories[handle]
            state[0].close()
            return 0
        destination, capacity, kind = args[1:]
        if (not 1 <= capacity <= MEMORY_SIZE or not 0 <= destination <= MEMORY_SIZE - capacity
                or not 0 <= kind < MEMORY_SIZE):
            return -2
        entry = self._peek_directory_entry(state)
        if entry is None:
            return 0
        count = self._store_text(memory, destination, capacity, entry.name)
        if count == -2:
            return -2
        state[1] = None
        if count < 0:
            return -1
        memory[kind] = self._directory_entry_kind(entry)
        return count

    @staticmethod
    def _peek_directory_entry(state):
        if state[1] is None:
            state[1] = next(state[0], None)
        return state[1]

    @classmethod
    def _directory_entry_kind(cls, entry):
        try:
            if sys.platform == "win32":
                return cls._entry_kind(entry.stat(follow_symlinks=False))
            if entry.is_file(follow_symlinks=False):
                return 1
            if entry.is_dir(follow_symlinks=False):
                return 2
        except OSError:
            pass
        return 3

    @staticmethod
    def _entry_kind(info):
        if sys.platform == "win32" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return 3
        return 1 if stat.S_ISREG(info.st_mode) else 2 if stat.S_ISDIR(info.st_mode) else 3

    def _file_info(self, memory, args):
        start, length, destination = args
        if not 0 <= destination <= MEMORY_SIZE - 3:
            return -1
        return self._inspect_path(self._path(memory, start, length), memory, destination)

    def file_info_text(self, path, memory, destination):
        if not 0 <= destination <= MEMORY_SIZE - 3 or not _valid_text_path(path):
            return -1
        try:
            return self._inspect_path(path, memory, destination)
        except (OSError, OverflowError, ValueError):
            return -1

    def _inspect_path(self, path, memory, destination):
        try:
            info = os.stat(path, follow_symlinks=False)
        except (FileNotFoundError, NotADirectoryError):
            return 0
        kind = self._entry_kind(info)
        size = info.st_size if kind == 1 else 0
        modified = info.st_mtime_ns // 1_000_000
        if not 0 <= size <= I64_MAX or not I64_MIN <= modified <= I64_MAX:
            return -1
        memory[destination:destination + 3] = [kind, size, modified]
        return 1

    def _open_file(self, path, mode):
        if not 0 <= mode <= 6:
            return -1
        if mode == 6:
            file = _open_regular_file(path)
        elif mode == 2:
            file = _open_append_file(path)
        else:
            file = open(path, ("rb", "wb", "ab", "r+b", "w+b", "x+b")[mode])
        handle = self.system_handles.allocate(file)
        self.files[handle] = file
        return handle

    def open_file_text(self, path, mode):
        if not _valid_text_path(path):
            return -1
        try:
            return self._open_file(path, mode)
        except (OSError, OverflowError, ValueError):
            return -1

    def write_file_atomic(self, path, data):
        if not _valid_text_path(path):
            return -1
        parent, name = os.path.split(path)
        if not name or name in {".", ".."}:
            return -1
        stage = None
        try:
            parent = os.path.realpath(parent or os.curdir, strict=True)
            prefix = "~yc-tmp-" if name.startswith(".") else ".yc-tmp-"
            fd, stage = tempfile.mkstemp(prefix=prefix, dir=parent)
            try:
                output = os.fdopen(fd, "wb")
            except BaseException:
                os.close(fd)
                raise
            with output:
                if output.write(data) != len(data):
                    return -1
            replace_output(stage, os.path.join(parent, name))
            stage = None
            return len(data)
        except (OSError, ValueError, MemoryError):
            return -1
        finally:
            if stage is not None:
                try:
                    os.unlink(stage)
                except OSError:
                    pass

    def unlink_file_text(self, path):
        if not _valid_text_path(path):
            return -1
        if sys.platform == "win32":
            # Python's os.unlink can also remove directory links on Windows.
            # Use the same file-only operation as the native runtime.
            import ctypes

            delete = ctypes.WinDLL("kernel32", use_last_error=True).DeleteFileW
            delete.argtypes = (ctypes.c_wchar_p,)
            delete.restype = ctypes.c_int
            if delete(path):
                return 0
            return -2 if ctypes.get_last_error() in (2, 3) else -1
        try:
            os.unlink(path)
            return 0
        except FileNotFoundError:
            return -2
        except (OSError, ValueError):
            return -1

    def replace_file_text(self, source, destination):
        if not _valid_text_path(source) or not _valid_text_path(destination):
            return -1
        try:
            replace_output(source, destination)
            return 0
        except (OSError, ValueError):
            return -1

    def write_file_text(self, handle, content):
        file = self.files.get(handle)
        if file is None or not file.writable():
            return -1
        written = 0
        data = memoryview(content)
        try:
            while written < len(data):
                count = file.write(data[written:])
                if not count:
                    return -1
                written += count
        except (OSError, OverflowError, ValueError):
            return -1
        return written

    def read_file_line_text(self, handle, maximum, materialize):
        file = self.files.get(handle)
        if file is None or not file.readable() or not 0 <= maximum <= _MAX_BUFFER_BYTES:
            return -1
        try:
            position = file.tell()
        except (OSError, ValueError):
            return -1
        error = -1
        try:
            data = file.readline(maximum + 3)
            if not data:
                return 0
            if data.endswith(b"\n"):
                data = data[:-2] if data.endswith(b"\r\n") else data[:-1]
            if len(data) <= maximum:
                return materialize(data)
            error = -2
        except UnicodeDecodeError:
            error = -3
        except (MemoryError, OverflowError):
            error = -4
        except (OSError, ValueError):
            pass
        try:
            file.seek(position)
        except (OSError, ValueError):
            return -5
        return error

    def _file_call(self, number, memory, args):
        if number == 9:
            path = self._path(memory, *args)
            try:
                mode = os.stat(path).st_mode
            except (FileNotFoundError, NotADirectoryError):
                return 0
            if stat.S_ISREG(mode):
                return 1
            if stat.S_ISDIR(mode):
                return 2
            return 3

        if number == 1:
            start, length, mode = args
            return self._open_file(self._path(memory, start, length), mode)

        handle, *params = args
        file = self.files.get(handle)
        if number == 10:
            return self._read_text_line(file, memory, *params)
        if file is None:
            return -3 if number == 8 else -1
        if number == 8:
            return self._read_codepoint(file)
        if number in (2, 3, 7):
            start, length = params
            if not (0 <= length <= MEMORY_SIZE and 0 <= start <= MEMORY_SIZE - length):
                return -1
            if number == 2:
                data = file.read(length)
                memory[start:start + len(data)] = data
                return len(data)
            if number == 7:
                return file.write("".join(map(chr, memory[start:start + length])).encode("utf-8"))
            return file.write(bytes(memory[start:start + length]))
        if number == 4:
            del self.files[handle]
            file.close()
            return 0
        if number in (5, 111):
            if number == 111 and not file.writable():
                return -1
            file.flush()
            if number == 111:
                os.fsync(file.fileno())
            return 0
        offset, origin = params
        if not 0 <= origin <= 2:
            return -1
        return file.seek(offset, origin)

    def _read_text_line(self, file, memory, start, capacity, size):
        if not (1 <= capacity <= MEMORY_SIZE and 0 <= start <= MEMORY_SIZE - capacity
                and 0 <= size < MEMORY_SIZE):
            return -2
        count = 0
        truncated = False
        ch = self._read_codepoint(file) if file is not None else -3
        first = ch
        while ch >= 0 and ch != 10:
            following = self._read_codepoint(file)
            if ch != 13 or following != 10:
                if count < capacity - 1:
                    memory[start + count] = ch
                    count += 1
                else:
                    truncated = True
            ch = following
        memory[start + count] = 0
        memory[size] = count
        if ch < -1:
            return ch - 1
        if first == -1:
            return -1
        return int(not truncated)

    @staticmethod
    def _read_codepoint(file):
        try:
            first = file.read(1)
            if not first:
                return -1
            lead = first[0]
            if lead < 0x80:
                return lead
            if 0xC2 <= lead <= 0xDF:
                units = 2
            elif 0xE0 <= lead <= 0xEF:
                units = 3
            elif 0xF0 <= lead <= 0xF4:
                units = 4
            else:
                return -2
            sequence = bytearray(first)
            for _ in range(units - 1):
                byte = file.read(1)
                if not byte or not 0x80 <= byte[0] <= 0xBF:
                    return -2
                sequence.extend(byte)
            return ord(sequence.decode("utf-8"))
        except UnicodeDecodeError:
            return -2
        except OSError:
            return -3

    def _register_socket(self, stream, kind):
        handle = self.system_handles.allocate(stream, network=True)
        self.sockets[handle] = stream, kind, 0, 0
        return handle

    def _wait_sockets(self, memory, args):
        handles, interests, events, count, timeout = args
        if not 1 <= count <= _NET_WAIT_SLOTS or not 0 <= timeout <= 2_147_483_647:
            return -1
        if any(not 0 <= start <= MEMORY_SIZE - count for start in (handles, interests, events)):
            return -1
        if abs(events - handles) < count or abs(events - interests) < count:
            return -1
        entries = []
        requested = {}
        for i in range(count):
            mask = memory[interests + i]
            if mask == 0:
                continue
            entry = self.sockets.get(memory[handles + i])
            if entry is None or not 1 <= mask <= 3 or (entry[1] == _TCP_LISTENER and mask != _NET_READ):
                return -1
            stream = entry[0]
            requested[stream] = requested.get(stream, 0) | mask
            entries.append((i, stream, mask))
        if not entries:
            return -1

        result = {}
        if sys.platform == "win32":
            readers = [stream for stream, mask in requested.items() if mask & _NET_READ]
            writers = [stream for stream, mask in requested.items() if mask & _NET_WRITE]
            readable, writable, failed = select(readers, writers, list(requested), timeout / 1000)
            result.update((stream, _NET_READ) for stream in readable)
            for stream in writable:
                result[stream] = result.get(stream, 0) | _NET_WRITE
            for stream in failed:
                result[stream] = requested[stream]
        else:
            poller = socket_select.poll()
            by_fileno = {}
            for stream, mask in requested.items():
                mode = ((socket_select.POLLIN if mask & _NET_READ else 0)
                        | (socket_select.POLLOUT if mask & _NET_WRITE else 0))
                poller.register(stream, mode)
                by_fileno[stream.fileno()] = stream
            for fd, mode in poller.poll(timeout):
                if mode & socket_select.POLLNVAL:
                    return -1
                stream = by_fileno[fd]
                if mode & (socket_select.POLLERR | socket_select.POLLHUP):
                    result[stream] = requested[stream]
                else:
                    result[stream] = ((_NET_READ if mode & socket_select.POLLIN else 0)
                                      | (_NET_WRITE if mode & socket_select.POLLOUT else 0))
        output = [0] * count
        for i, stream, mask in entries:
            output[i] = result.get(stream, 0) & mask
        memory[events:events + count] = output
        return sum(value != 0 for value in output)

    def _socket_call(self, number, memory, args):
        if number == 119:
            return self._wait_sockets(memory, args)
        if number == 40:
            import socket

            start, length, port = args
            if not (1 <= length <= 253 and 0 <= start <= MEMORY_SIZE - length and 1 <= port <= 65535):
                return -1
            name = bytes(memory[start:start + length]).decode("ascii")
            if not all(char.isalnum() or char in ".-" for char in name):
                return -1
            return self._register_socket(socket.create_connection((name, port)), _TCP_STREAM)

        if number in (32, 33, 45, 107):
            import socket

            family, endpoint = self._numeric_endpoint(memory, args[:3])
            if number in (33, 107) and endpoint[1] == 0:
                return -1
            if number == 107 and not 1 <= args[3] <= 2_147_483_647:
                return -1
            kind = {32: _TCP_LISTENER, 33: _TCP_STREAM, 45: _UDP, 107: _TCP_STREAM}[number]
            stream = socket.socket(family, socket.SOCK_DGRAM if kind == _UDP else socket.SOCK_STREAM)
            try:
                if kind == _TCP_STREAM:
                    if number == 107:
                        stream.settimeout(args[3] / 1000)
                    stream.connect(endpoint)
                    if number == 107:
                        stream.settimeout(None)
                else:
                    stream.bind(endpoint)
                    if kind == _TCP_LISTENER:
                        stream.listen(16)
            except TimeoutError:
                stream.close()
                return -2 if number == 107 else -1
            except BaseException:
                stream.close()
                raise
            return self._register_socket(stream, kind)

        handle, *params = args
        entry = self.sockets.get(handle)
        if entry is None:
            return -1
        stream, kind, timeout, write_timeout = entry
        if number in (46, 47):
            if kind != _UDP:
                return -1
            return self._datagram_call(number, stream, timeout, write_timeout, memory, params)
        if number in (43, 44):
            destination, capacity, port_index = params
            if not 1 <= capacity <= MEMORY_SIZE or not 0 <= destination <= MEMORY_SIZE - capacity:
                return -2
            if not 0 <= port_index < MEMORY_SIZE or (number == 43 and kind != _TCP_STREAM):
                return -1
            endpoint = stream.getpeername() if number == 43 else stream.getsockname()
            host, port = endpoint[:2]
            size = self._store_text(memory, destination, capacity, host.partition("%")[0])
            if size >= 0:
                memory[port_index] = port
            return size
        if number == 34:
            if kind != _TCP_LISTENER:
                return -1
            if timeout and not select([stream], [], [], timeout / 1000)[0]:
                return -2
            child, _ = stream.accept()
            return self._register_socket(child, _TCP_STREAM)
        if number in (35, 36, 100):
            start, length = params[:2]
            if kind != _TCP_STREAM or not (0 <= length <= MEMORY_SIZE and 0 <= start <= MEMORY_SIZE - length):
                return -1
            if number == 100:
                timeout = params[2]
                if not 0 <= timeout <= 2_147_483_647:
                    return -1
            if length == 0:
                return 0
            if number != 36:
                if (number == 100 or timeout) and not select([stream], [], [], timeout / 1000)[0]:
                    return -2
                try:
                    data = stream.recv(min(length, 2048))
                except BlockingIOError:
                    return -2
                memory[start:start + len(data)] = data
                return len(data)
            payload = bytes(memory[start:start + length])
            return self._send_tcp(stream, payload[:2048], write_timeout)
        if number == 37:
            del self.sockets[handle]
            stream.close()
            return 0
        if number == 39:
            timeout = params[0]
            if not 0 <= timeout <= 2_147_483_647:
                return -1
            self.sockets[handle] = stream, kind, timeout, write_timeout
            return 0
        if number == 42:
            write_timeout = params[0]
            if kind == _TCP_LISTENER or not 0 <= write_timeout <= 2_147_483_647:
                return -1
            self.sockets[handle] = stream, kind, timeout, write_timeout
            return 0
        if number == 122:
            if kind != _TCP_STREAM or params[0] not in (0, 1):
                return -1
            stream.setblocking(params[0] == 0)
            return 0
        if number == 41:
            import socket

            if kind != _TCP_STREAM:
                return -1
            stream.shutdown(socket.SHUT_WR)
            return 0
        return stream.getsockname()[1]


    @staticmethod
    def _numeric_endpoint(memory, args):
        import socket

        start, length, port = args
        if not (2 <= length <= 45 and 0 <= start <= MEMORY_SIZE - length and 0 <= port <= 65535):
            raise ValueError("invalid numeric endpoint")
        address = bytes(memory[start:start + length]).decode("ascii")
        if "\0" in address:
            raise ValueError("invalid numeric address")
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        socket.inet_pton(family, address)
        return family, (address, port)

    def _datagram_call(self, number, stream, timeout, write_timeout, memory, args):
        start, capacity = args[:2]
        if not (0 <= capacity <= _MAX_DATAGRAM and 0 <= start <= MEMORY_SIZE - capacity):
            return -1
        if number == 46:
            _, endpoint = self._numeric_endpoint(memory, args[2:])
            if endpoint[1] == 0:
                return -1
            payload = bytes(memory[start:start + capacity])
            if write_timeout == 0:
                return stream.sendto(payload, endpoint)
            stream.settimeout(write_timeout / 1000)
            try:
                return stream.sendto(payload, endpoint)
            except TimeoutError:
                return -2
            finally:
                stream.settimeout(None)

        address, address_capacity, port_index = args[2:]
        if not (1 <= address_capacity <= MEMORY_SIZE and 0 <= address <= MEMORY_SIZE - address_capacity
                and 0 <= port_index < MEMORY_SIZE):
            return -1
        spans = [(address, address + address_capacity), (port_index, port_index + 1)]
        if capacity:
            spans.append((start, start + capacity))
        spans.sort()
        if any(end > next_start for (_, end), (next_start, _) in zip(spans, spans[1:])):
            return -1
        if timeout and not select([stream], [], [], timeout / 1000)[0]:
            return -2
        payload, endpoint = stream.recvfrom(_MAX_DATAGRAM)
        host, port = endpoint[:2]
        host = host.partition("%")[0]
        if len(payload) > capacity or len(host) >= address_capacity:
            return -3
        self._store_text(memory, address, address_capacity, host)
        memory[port_index] = port
        memory[start:start + len(payload)] = payload
        return len(payload)
