#ifndef _WIN32
#ifndef _DEFAULT_SOURCE
#define _DEFAULT_SOURCE
#endif
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"
#include "native_text.h"

#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <wchar.h>
#else
#include <dirent.h>
#include <fcntl.h>
#include <time.h>
#include <unistd.h>
#endif

enum { PATH_CAPACITY = 4096, IO_CHUNK = 2048 };

enum { Y_FILE_READ_ONLY, Y_FILE_WRITE_ONLY, Y_FILE_APPEND_ONLY, Y_FILE_UPDATE, Y_FILE_REPLACE, Y_FILE_CREATE_NEW,
       Y_FILE_READ_REGULAR };
enum { Y_FILE_NO_OPERATION, Y_FILE_READING, Y_FILE_WRITING };

typedef struct YFile {
    int64_t handle;
    FILE *file;
    int mode;
    int operation;
    struct YFile *next;
} YFile;

typedef struct YDirectory {
    int64_t handle;
#ifdef _WIN32
    HANDLE search;
    WIN32_FIND_DATAW entry;
    int pending;
#else
    DIR *directory;
    struct dirent *entry;
#endif
    struct YDirectory *next;
} YDirectory;

static _Thread_local YDirectory *directories;
static _Thread_local YFile *files;
static _Thread_local int cleanup_registered;

static int valid_span(int64_t start, int64_t length) {
    return length >= 0 && length <= Y_MEMORY_SIZE && start >= 0 && start <= Y_MEMORY_SIZE - length;
}

static YHostChar *host_text(const int64_t *points, int64_t length) {
    YHostChar *text = malloc((length * Y_HOST_TEXT_UNITS + 1) * sizeof(*text));
    if (!text) return NULL;
    size_t size = 0;
    for (int64_t i = 0; i < length; ++i) {
        int64_t point = points[i];
        if (point <= 0 || point > 0x10FFFF || (point >= 0xD800 && point <= 0xDFFF)) {
            free(text);
            return NULL;
        }
#ifdef _WIN32
        if (point < 0x10000) {
            text[size++] = (WCHAR)point;
        } else {
            point -= 0x10000;
            text[size++] = (WCHAR)(0xD800 + (point >> 10));
            text[size++] = (WCHAR)(0xDC00 + (point & 0x3FF));
        }
#else
        unsigned char encoded[4];
        int units = y_encode_utf8(point, encoded);
        for (int i = 0; i < units; ++i) text[size++] = (char)encoded[i];
#endif
    }
    text[size] = 0;
    return text;
}

static FILE *open_regular_file(const YHostChar *path) {
#ifdef _WIN32
    HANDLE handle = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (handle == INVALID_HANDLE_VALUE) return NULL;
    BY_HANDLE_FILE_INFORMATION information;
    if (GetFileType(handle) != FILE_TYPE_DISK || !GetFileInformationByHandle(handle, &information)
        || (information.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))) {
        CloseHandle(handle);
        return NULL;
    }
    int fd = _open_osfhandle((intptr_t)handle, _O_RDONLY | _O_BINARY);
    if (fd < 0) {
        CloseHandle(handle);
        return NULL;
    }
    FILE *file = _fdopen(fd, "rb");
    if (!file) _close(fd);
#else
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return NULL;
    struct stat information;
    if (fstat(fd, &information) != 0 || !S_ISREG(information.st_mode)) {
        close(fd);
        return NULL;
    }
    FILE *file = fdopen(fd, "rb");
    if (!file) close(fd);
#endif
    return file;
}

static FILE *open_path(const int64_t *points, int64_t length, int64_t mode) {
    YHostChar *path = host_text(points, length);
    if (!path) return NULL;
    if (mode == Y_FILE_READ_REGULAR) {
        FILE *file = open_regular_file(path);
        free(path);
        return file;
    }
#ifdef _WIN32
    static const WCHAR *modes[] = {L"rb", L"wb", L"ab", L"r+b", L"w+b"};
    FILE *file = NULL;
    if (mode == Y_FILE_CREATE_NEW) {
        int fd = _wopen(path, _O_CREAT | _O_EXCL | _O_RDWR | _O_BINARY, _S_IREAD | _S_IWRITE);
        if (fd >= 0) {
            file = _fdopen(fd, "w+b");
            if (!file) _close(fd);
        }
    } else {
        file = _wfopen(path, modes[mode]);
    }
#else
    static const char *modes[] = {"rb", "wb", "ab", "r+b", "w+b", "w+bx"};
    FILE *file = fopen(path, modes[mode]);
#endif
    free(path);
    return file;
}

static int64_t path_kind(const int64_t *memory, const int64_t *args) {
    int64_t start = args[0], length = args[1];
    if (length < 1 || length > PATH_CAPACITY || !valid_span(start, length)) return -1;
    YHostChar *path = host_text(memory + start, length);
    if (!path) return -1;
#ifdef _WIN32
    struct _stat64 status;
    int result = _wstat64(path, &status);
#else
    struct stat status;
    int result = stat(path, &status);
#endif
    int failure = errno;
    free(path);
    if (result != 0) return failure == ENOENT || failure == ENOTDIR ? 0 : -1;
#ifdef _WIN32
    int mode = status.st_mode & _S_IFMT;
    return mode == _S_IFREG ? 1 : mode == _S_IFDIR ? 2 : 3;
#else
    return S_ISREG(status.st_mode) ? 1 : S_ISDIR(status.st_mode) ? 2 : 3;
#endif
}

static int close_directory(YDirectory *entry) {
#ifdef _WIN32
    int success = entry->search == INVALID_HANDLE_VALUE || FindClose(entry->search);
#else
    int success = closedir(entry->directory) == 0;
#endif
    free(entry);
    return success ? 0 : -1;
}

static void cleanup_filesystem(void) {
    while (directories) {
        YDirectory *entry = directories;
        directories = entry->next;
        (void)close_directory(entry);
    }
    while (files) {
        YFile *entry = files;
        files = entry->next;
        (void)fclose(entry->file);
        free(entry);
    }
}

static int register_filesystem_cleanup(void) {
    if (!cleanup_registered) {
        if (y_in_worker()) {
            if (!y_register_worker_cleanup(cleanup_filesystem)) return 0;
        } else if (atexit(cleanup_filesystem) != 0) {
            return 0;
        }
        cleanup_registered = 1;
    }
    return 1;
}

static int64_t open_directory(const YHostChar *path) {
    if (!register_filesystem_cleanup()) return -1;
    YDirectory *entry = calloc(1, sizeof(*entry));
    if (!entry) return -1;
#ifdef _WIN32
    size_t length = wcslen(path);
    WCHAR query[PATH_CAPACITY * Y_HOST_TEXT_UNITS + 3];
    memcpy(query, path, length * sizeof(*query));
    // A bare drive name refers to that drive's working directory.
    if (length == 2 && query[1] == L':' &&
        ((query[0] >= L'A' && query[0] <= L'Z') || (query[0] >= L'a' && query[0] <= L'z')))
        query[length++] = L'.';
    query[length] = 0;
    DWORD attributes = GetFileAttributesW(query);
    if (attributes == INVALID_FILE_ATTRIBUTES || !(attributes & FILE_ATTRIBUTE_DIRECTORY)) {
        free(entry);
        return -1;
    }
    if (query[length - 1] != L'\\' && query[length - 1] != L'/') query[length++] = L'\\';
    query[length++] = L'*';
    query[length] = 0;
    entry->search = FindFirstFileW(query, &entry->entry);
    if (entry->search != INVALID_HANDLE_VALUE) {
        entry->pending = 1;
    } else if (GetLastError() != ERROR_FILE_NOT_FOUND) {
        free(entry);
        return -1;
    }
#else
    entry->directory = opendir(path);
    if (!entry->directory) {
        free(entry);
        return -1;
    }
#endif
    entry->handle = y_allocate_host_handle(0);
    if (entry->handle < 0) {
        (void)close_directory(entry);
        return -1;
    }
    entry->next = directories;
    directories = entry;
    return entry->handle;
}

static int dot_entry(const YHostChar *name) {
    return name[0] == '.' && (!name[1] || (name[1] == '.' && !name[2]));
}

#ifndef _WIN32
static int directory_entry_kind(DIR *directory, const struct dirent *entry) {
#if defined(DT_UNKNOWN) && defined(DT_REG) && defined(DT_DIR)
    if (entry->d_type == DT_REG) return 1;
    if (entry->d_type == DT_DIR) return 2;
    if (entry->d_type != DT_UNKNOWN) return 3;
#endif
    struct stat status;
    if (fstatat(dirfd(directory), entry->d_name, &status, AT_SYMLINK_NOFOLLOW) != 0) return 3;
    return S_ISREG(status.st_mode) ? 1 : S_ISDIR(status.st_mode) ? 2 : 3;
}
#endif

static int64_t read_directory(YDirectory *directory, int64_t *name, int64_t capacity, int64_t *kind) {
    for (;;) {
#ifdef _WIN32
        if (directory->search == INVALID_HANDLE_VALUE) return 0;
        if (!directory->pending && !FindNextFileW(directory->search, &directory->entry))
            return GetLastError() == ERROR_NO_MORE_FILES ? 0 : -1;
        const YHostChar *entry = directory->entry.cFileName;
        directory->pending = 0;
#else
        if (!directory->entry) {
            errno = 0;
            directory->entry = readdir(directory->directory);
            if (!directory->entry) return errno ? -1 : 0;
        }
        struct dirent *record = directory->entry;
        const YHostChar *entry = record->d_name;
        directory->entry = NULL;
#endif
        if (dot_entry(entry)) continue;
        int64_t size = y_store_text(entry, name, capacity);
        if (size == -2) {
#ifdef _WIN32
            directory->pending = 1;
#else
            directory->entry = record;
#endif
            return -2;
        }
        if (size < 0) return -1;
#ifdef _WIN32
        DWORD flags = directory->entry.dwFileAttributes;
        *kind = flags & FILE_ATTRIBUTE_REPARSE_POINT ? 3 : flags & FILE_ATTRIBUTE_DIRECTORY ? 2 : 1;
#else
        *kind = directory_entry_kind(directory->directory, record);
#endif
        return size;
    }
}

static int64_t directory_call(int64_t *memory, int64_t service, const int64_t *args) {
    if (service == 11 || service == 14 || service == 15) {
        int64_t start = args[0], length = args[1];
        if (length < 1 || length > PATH_CAPACITY || !valid_span(start, length)) return -1;
        YHostChar *path = host_text(memory + start, length);
        if (!path) return -1;
        int64_t result;
        if (service == 11) {
            result = open_directory(path);
        } else {
#ifdef _WIN32
            result = (service == 14 ? CreateDirectoryW(path, NULL) : RemoveDirectoryW(path)) ? 0 : -1;
#else
            result = service == 14 ? mkdir(path, 0777) : rmdir(path);
#endif
        }
        free(path);
        return result;
    }

    YDirectory **slot = &directories;
    while (*slot && (*slot)->handle != args[0]) slot = &(*slot)->next;
    YDirectory *entry = *slot;
    if (!entry) return -1;
    if (service == 13) {
        *slot = entry->next;
        return close_directory(entry);
    }
    int64_t start = args[1], capacity = args[2], kind = args[3];
    if (capacity < 1 || !valid_span(start, capacity) || !valid_span(kind, 1)) return -2;
    return read_directory(entry, memory + start, capacity, memory + kind);
}

static int64_t open_file(int64_t *memory, const int64_t *args) {
    int64_t start = args[0], length = args[1], mode = args[2];
    if (length < 1 || length > PATH_CAPACITY || !valid_span(start, length)
        || mode < Y_FILE_READ_ONLY || mode > Y_FILE_READ_REGULAR || !register_filesystem_cleanup())
        return -1;
    YFile *entry = malloc(sizeof(*entry));
    if (!entry) return -1;
    FILE *file = open_path(memory + start, length, mode);
    if (!file) {
        free(entry);
        return -1;
    }
    int64_t handle = y_allocate_host_handle(0);
    if (handle < 0) {
        (void)fclose(file);
        free(entry);
        return -1;
    }
    int operation_mode = mode == Y_FILE_READ_REGULAR ? Y_FILE_READ_ONLY : (int)mode;
    *entry = (YFile){handle, file, operation_mode, Y_FILE_NO_OPERATION, files};
    files = entry;
    return entry->handle;
}

static int64_t transfer_file(FILE *file, int64_t *cells, int64_t count, int write) {
    unsigned char bytes[IO_CHUNK];
    if (write) {
        for (int64_t i = 0; i < count; ++i) {
            if (cells[i] < 0 || cells[i] > 255) return -1;
        }
    }
    int64_t transferred = 0;
    while (transferred < count) {
        int64_t remaining = count - transferred;
        size_t chunk = remaining > IO_CHUNK ? IO_CHUNK : (size_t)remaining;
        size_t processed;
        if (write) {
            for (size_t i = 0; i < chunk; ++i) bytes[i] = (unsigned char)cells[transferred + i];
            processed = fwrite(bytes, 1, chunk, file);
        } else {
            processed = fread(bytes, 1, chunk, file);
            for (size_t i = 0; i < processed; ++i) cells[transferred + i] = bytes[i];
        }
        transferred += processed;
        if (processed != chunk) break;
    }
    return transferred == 0 && ferror(file) ? -1 : transferred;
}

static int64_t write_text(FILE *file, const int64_t *points, int64_t length) {
    if (length == 0) return 0;
    unsigned char *bytes = malloc(length * 4);
    if (!bytes) return -1;
    size_t total = 0;
    for (int64_t i = 0; i < length; ++i) {
        int count = y_encode_utf8(points[i], bytes + total);
        if (!count) {
            free(bytes);
            return -1;
        }
        total += count;
    }
    size_t written = fwrite(bytes, 1, total, file);
    free(bytes);
    return written == 0 && ferror(file) ? -1 : (int64_t)written;
}

static int64_t read_text_line(FILE *file, int64_t *text, int64_t capacity, int64_t *size) {
    int64_t count = 0;
    int truncated = 0;
    int64_t ch = file ? y_read_utf8(file) : -3;
    int64_t first = ch;
    while (ch >= 0 && ch != '\n') {
        int64_t next = y_read_utf8(file);
        if (ch != '\r' || next != '\n') {
            if (count < capacity - 1) {
                text[count++] = ch;
            } else {
                truncated = 1;
            }
        }
        ch = next;
    }
    text[count] = 0;
    *size = count;
    if (ch < -1) return ch - 1;
    if (first == -1) return -1;
    return !truncated;
}

static int seek_file(FILE *file, int64_t offset, int origin) {
#ifdef _WIN32
    return _fseeki64(file, offset, origin);
#else
    return fseeko(file, offset, origin);
#endif
}

static int begin_file_operation(YFile *entry, int operation) {
    if (entry->mode == Y_FILE_READ_ONLY) return operation == Y_FILE_READING;
    if (entry->mode == Y_FILE_WRITE_ONLY || entry->mode == Y_FILE_APPEND_ONLY) return operation == Y_FILE_WRITING;
    if (entry->operation == Y_FILE_READING && operation == Y_FILE_WRITING) {
        // Synchronize the file position with any buffered input.
        if (seek_file(entry->file, 0, SEEK_CUR) != 0) return 0;
    } else if (entry->operation == Y_FILE_WRITING && operation == Y_FILE_READING) {
        if (fflush(entry->file) != 0) return 0;
    }
    entry->operation = operation;
    return 1;
}

static YFile **file_slot(int64_t handle) {
    YFile **slot = &files;
    while (*slot && (*slot)->handle != handle) slot = &(*slot)->next;
    return slot;
}

int64_t y_file_read_packed(int64_t handle, unsigned char *output, size_t count) {
    YFile *entry = *file_slot(handle);
    if (!entry || !begin_file_operation(entry, Y_FILE_READING)) return -1;
    if (!count) return 0;
    size_t length = fread(output, 1, count, entry->file);
    return length == 0 && ferror(entry->file) ? -1 : (int64_t)length;
}

int64_t y_file_write_packed(int64_t handle, const unsigned char *input, size_t count) {
    YFile *entry = *file_slot(handle);
    if (!entry || !begin_file_operation(entry, Y_FILE_WRITING)) return -1;
    if (!count) return 0;
    size_t length = fwrite(input, 1, count, entry->file);
    return length == 0 && ferror(entry->file) ? -1 : (int64_t)length;
}

static int64_t file_call(int64_t *memory, int64_t service, const int64_t *args) {
    if (service == 1) return open_file(memory, args);
    YFile **slot = file_slot(args[0]);
    YFile *entry = *slot;
    if (service == 10) {
        int64_t start = args[1], capacity = args[2], size = args[3];
        if (capacity < 1 || !valid_span(start, capacity) || !valid_span(size, 1)) return -2;
        FILE *stream = entry && begin_file_operation(entry, Y_FILE_READING) ? entry->file : NULL;
        return read_text_line(stream, memory + start, capacity, memory + size);
    }
    if (!entry) return service == 8 ? -3 : -1;
    FILE *file = entry->file;
    if (service == 8) return begin_file_operation(entry, Y_FILE_READING) ? y_read_utf8(file) : -3;
    if (service == 7) {
        if (!valid_span(args[1], args[2]) || !begin_file_operation(entry, Y_FILE_WRITING)) return -1;
        return write_text(file, memory + args[1], args[2]);
    }
    if (service == 2 || service == 3) {
        int operation = service == 3 ? Y_FILE_WRITING : Y_FILE_READING;
        if (!valid_span(args[1], args[2]) || !begin_file_operation(entry, operation)) return -1;
        return transfer_file(file, memory + args[1], args[2], service == 3);
    }
    if (service == 4) {
        *slot = entry->next;
        free(entry);
        return fclose(file) == 0 ? 0 : -1;
    }
    if (service == 5 || service == 111) {
        if (service == 111 && entry->mode == Y_FILE_READ_ONLY) return -1;
        int writing = entry->mode == Y_FILE_WRITE_ONLY || entry->mode == Y_FILE_APPEND_ONLY || entry->operation == Y_FILE_WRITING;
        if (writing && fflush(file) != 0) return -1;
        if (service == 5) return 0;
#ifdef _WIN32
        return _commit(_fileno(file));
#else
        return fsync(fileno(file));
#endif
    }
    static const int origins[] = {SEEK_SET, SEEK_CUR, SEEK_END};
    if (args[2] < 0 || args[2] > 2 || seek_file(file, args[1], origins[args[2]]) != 0) return -1;
    entry->operation = Y_FILE_NO_OPERATION;
#ifdef _WIN32
    return _ftelli64(file);
#else
    return ftello(file);
#endif
}

#ifdef _WIN32
static int replace_output(const wchar_t *source, const wchar_t *destination) {
    for (unsigned attempt = 0; ; ++attempt) {
        if (MoveFileExW(source, destination, MOVEFILE_REPLACE_EXISTING)) return 0;
        DWORD error = GetLastError();
        // Match the bounded retry used by the VM and the compiler's output writer.
        if (attempt == 3 || (error != ERROR_ACCESS_DENIED && error != ERROR_SHARING_VIOLATION &&
                             error != ERROR_LOCK_VIOLATION)) return -1;
        Sleep(15 * (attempt + 1));
    }
}
#endif

static int64_t change_path(const int64_t *memory, const int64_t *args, int replace) {
    int64_t start = args[0], length = args[1];
    if (length < 1 || length > PATH_CAPACITY || !valid_span(start, length)) return -1;
    if (replace && (args[3] < 1 || args[3] > PATH_CAPACITY || !valid_span(args[2], args[3])))
        return -1;
    YHostChar *path = host_text(memory + start, length);
    if (!path) return -1;
    int status = -1;
    if (replace) {
        YHostChar *destination = host_text(memory + args[2], args[3]);
        if (destination) {
#ifdef _WIN32
            status = replace_output(path, destination);
#else
            status = rename(path, destination);
#endif
            free(destination);
        }
    } else {
#ifdef _WIN32
        status = DeleteFileW(path) ? 0 : -1;
#else
        status = unlink(path);
#endif
    }
    free(path);
    return status == 0 ? 0 : -1;
}

#ifdef _WIN32
static int64_t filetime_millis(FILETIME time) {
    uint64_t ticks = ((uint64_t)time.dwHighDateTime << 32) | time.dwLowDateTime;
    return (int64_t)(ticks / UINT64_C(10000)) - INT64_C(11644473600000);
}
#endif

static int64_t file_info(int64_t *memory, const int64_t *args) {
    int64_t start = args[0], length = args[1], destination = args[2];
    if (length < 1 || length > PATH_CAPACITY || !valid_span(start, length) || !valid_span(destination, 3))
        return -1;
    YHostChar *path = host_text(memory + start, length);
    if (!path) return -1;
    int64_t kind, size, modified;
#ifdef _WIN32
    WIN32_FILE_ATTRIBUTE_DATA information;
    BOOL found = GetFileAttributesExW(path, GetFileExInfoStandard, &information);
    DWORD error = found ? ERROR_SUCCESS : GetLastError();
    free(path);
    if (!found) return error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND ? 0 : -1;
    DWORD attributes = information.dwFileAttributes;
    kind = attributes & FILE_ATTRIBUTE_REPARSE_POINT ? 3 : attributes & FILE_ATTRIBUTE_DIRECTORY ? 2 : 1;
    uint64_t bytes = ((uint64_t)information.nFileSizeHigh << 32) | information.nFileSizeLow;
    if (kind == 1 && bytes > INT64_MAX) return -1;
    size = kind == 1 ? (int64_t)bytes : 0;
    if (!information.ftLastWriteTime.dwLowDateTime && !information.ftLastWriteTime.dwHighDateTime)
        modified = 0;
    else
        modified = filetime_millis(information.ftLastWriteTime);
#else
    struct stat information;
    int found = lstat(path, &information);
    int error = errno;
    free(path);
    if (found != 0) return error == ENOENT || error == ENOTDIR ? 0 : -1;
    kind = S_ISREG(information.st_mode) ? 1 : S_ISDIR(information.st_mode) ? 2 : 3;
    size = kind == 1 ? information.st_size : 0;
    if (size < 0) return -1;
    int64_t seconds = information.st_mtim.tv_sec;
    if (seconds < INT64_MIN / 1000 || seconds > INT64_MAX / 1000) return -1;
    int64_t fraction = information.st_mtim.tv_nsec / 1000000;
    modified = seconds * 1000;
    if (modified > INT64_MAX - fraction) return -1;
    modified += fraction;
#endif
    memory[destination] = kind;
    memory[destination + 1] = size;
    memory[destination + 2] = modified;
    return 1;
}

static int64_t clock_call(int64_t service) {
#ifdef _WIN32
    if (service == 16) return GetCurrentProcessId();
    if (service == 18) return GetTickCount64();
    FILETIME time;
    GetSystemTimeAsFileTime(&time);
    return filetime_millis(time);
#else
    if (service == 16) return getpid();
    struct timespec time;
    if (clock_gettime(service == 17 ? CLOCK_REALTIME : CLOCK_MONOTONIC, &time) != 0) return -1;
    return (int64_t)time.tv_sec * 1000 + time.tv_nsec / 1000000;
#endif
}

static int64_t read_environment(int64_t *memory, const int64_t *args) {
    int64_t start = args[0], length = args[1], destination = args[2], capacity = args[3];
    if (length < 1 || length > PATH_CAPACITY || !valid_span(start, length)
        || capacity < 1 || !valid_span(destination, capacity))
        return -1;
    for (int64_t i = 0; i < length; ++i) {
        if (memory[start + i] == '=') return -1;
    }
    YHostChar *name = host_text(memory + start, length);
    if (!name) return -1;
#ifdef _WIN32
    SetLastError(ERROR_SUCCESS);
    DWORD units = GetEnvironmentVariableW(name, NULL, 0);
    if (units == 0 && GetLastError() != ERROR_SUCCESS) {
        free(name);
        return -1;
    }
    WCHAR *value = calloc((size_t)units + 1, sizeof(*value));
    if (value && units && GetEnvironmentVariableW(name, value, units) >= units) {
        free(value);
        value = NULL;
    }
#else
    const char *value = getenv(name);
#endif
    free(name);
    if (!value) return -1;
    int64_t result = y_store_text(value, memory + destination, capacity);
#ifdef _WIN32
    free(value);
#endif
    return result;
}

static int64_t working_directory(int64_t *memory, const int64_t *args) {
    int64_t destination = args[0], capacity = args[1];
    if (capacity < 1 || !valid_span(destination, capacity)) return -1;
#ifdef _WIN32
    DWORD required = GetCurrentDirectoryW(0, NULL);
    if (!required) return -1;
    YHostChar *path = malloc((size_t)required * sizeof(*path));
    if (!path) return -1;
    DWORD length = GetCurrentDirectoryW(required, path);
    if (!length || length >= required) {
        free(path);
        return -1;
    }
#else
    YHostChar *path = getcwd(NULL, 0);
    if (!path) return -1;
#endif
    int64_t result = y_store_text(path, memory + destination, capacity);
    free(path);
    return result;
}

static int64_t sleep_for(int64_t milliseconds) {
    if (milliseconds < 0 || milliseconds > INT_MAX) return -1;
#ifdef _WIN32
    Sleep((DWORD)milliseconds);
#else
    struct timespec interval = {milliseconds / 1000, (milliseconds % 1000) * 1000000};
    while (nanosleep(&interval, &interval) != 0) {
        if (errno != EINTR) return -1;
    }
#endif
    return 0;
}

int64_t y_system_call(int64_t *memory, int64_t service) {
    if (service >= 16 && service <= 18) return clock_call(service);
    if (service == 21) {
#ifdef _WIN32
        return 1;
#else
        return 2;
#endif
    }
    static const unsigned char arities[] = {
        0, 3, 3, 3, 1, 1, 3, 3, 1, 2, 4, 2, 4, 1, 2, 2, 0, 0, 0, 4, 1,
        0, 0, 0, 0, 2, 0, 0, 0, 2, 4, 3
    };
    if (service != 111 && (service < 1 || service >= (int64_t)sizeof arities || !arities[service])) return -1;
    int arity = service == 111 ? 1 : arities[service];
    if (service == 20) arity = 1;
    int64_t frame = memory[Y_EBP];
    if (!valid_span(frame, arity)) return service == 8 ? -3 : -1;
    if (service == 9) return path_kind(memory, memory + frame);
    if (service >= 11 && service <= 15) return directory_call(memory, service, memory + frame);
    if (service == 19) return read_environment(memory, memory + frame);
    if (service == 20) return sleep_for(memory[frame]);
    if (service == 25) return working_directory(memory, memory + frame);
    if (service == 31) return file_info(memory, memory + frame);
    if (service == 29 || service == 30) return change_path(memory, memory + frame, service == 30);
    return file_call(memory, service, memory + frame);
}
