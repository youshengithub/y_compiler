#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"
#include "native_text.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#else
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
extern char **environ;
#endif

#define Y_CHILD_ARGS 256
#define Y_CHILD_INFO 6
#define Y_WINDOWS_COMMAND_CAPACITY 32767

static int make_arguments(const int64_t *arguments, size_t count, char **argv, YTextResolver resolve) {
    for (size_t i = 0; i < count; ++i) {
        YTextView text;
        if (!resolve(arguments[i], &text) || text.bytes == SIZE_MAX
            || memchr(text.data, 0, text.bytes)) return 0;
#ifdef _WIN32
        // UTF-8 can use three bytes per UTF-16 code unit. Check the actual
        // quoted UTF-16 length when constructing the command line.
        if (text.bytes > 3 * (Y_WINDOWS_COMMAND_CAPACITY - 1)) return 0;
#endif
        argv[i] = malloc(text.bytes + 1);
        if (!argv[i]) return 0;
        memcpy(argv[i], text.data, text.bytes);
        argv[i][text.bytes] = '\0';
    }
    return argv[0][0] != '\0';
}

#ifdef _WIN32
static HANDLE capture_file(void) {
    wchar_t directory[MAX_PATH], filename[MAX_PATH];
    DWORD size = GetTempPathW(MAX_PATH, directory);
    if (!size || size >= MAX_PATH || !GetTempFileNameW(directory, L"ycp", 0, filename))
        return INVALID_HANDLE_VALUE;
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), NULL, TRUE};
    HANDLE file = CreateFileW(filename, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              &attributes, OPEN_EXISTING, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, NULL);
    if (file == INVALID_HANDLE_VALUE) DeleteFileW(filename);
    return file;
}

static int quote_arguments(char **argv, wchar_t *command, size_t capacity) {
    size_t used = 0;
    int success = 0;
    wchar_t *wide = malloc(capacity * sizeof(*wide));
    if (!wide) return 0;
    for (size_t i = 0; argv[i]; ++i) {
        int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, argv[i], -1, wide, (int)capacity);
        if (!length || capacity - used < 3 + (i != 0)) goto done;
        if (i == 0 && length > 4) {
            const wchar_t *suffix = wide + length - 5;
            if (!_wcsicmp(suffix, L".bat") || !_wcsicmp(suffix, L".cmd")) goto done;
        }
        if (i) command[used++] = L' ';
        command[used++] = L'"';
        size_t slashes = 0;
        for (const wchar_t *cursor = wide; ; ++cursor) {
            if (*cursor == L'\\') {
                ++slashes;
                continue;
            }
            size_t repeat = (*cursor == L'"' || !*cursor) ? 2 * slashes : slashes;
            size_t literal = *cursor ? 1 + (*cursor == L'"') : 0;
            // Keep room for this argument's closing quote and the final NUL.
            if (repeat + literal > capacity - used - 2) goto done;
            while (repeat--) command[used++] = L'\\';
            slashes = 0;
            if (!*cursor) break;
            if (*cursor == L'"') command[used++] = L'\\';
            command[used++] = *cursor;
        }
        command[used++] = L'"';
    }
    command[used] = 0;
    success = 1;
done:
    free(wide);
    return success;
}

static int capture(HANDLE file, unsigned char *data, size_t capacity, int64_t *size, int64_t *truncated) {
    LARGE_INTEGER total, zero = {0};
    DWORD read = 0;
    if (!GetFileSizeEx(file, &total) || !SetFilePointerEx(file, zero, NULL, FILE_BEGIN)
        || (capacity && !ReadFile(file, data, (DWORD)capacity, &read, NULL))) return 0;
    *size = read;
    *truncated = total.QuadPart > (int64_t)read;
    return 1;
}

static int run_child(char **argv, int64_t timeout, unsigned char *out, size_t out_size,
                     unsigned char *err, size_t err_size, int64_t *info) {
    int status = 0;
    SECURITY_ATTRIBUTES security = {sizeof(security), NULL, TRUE};
    HANDLE handles[] = {CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                    &security, OPEN_EXISTING, 0, NULL),
                        capture_file(), capture_file()};
    wchar_t *command = malloc(Y_WINDOWS_COMMAND_CAPACITY * sizeof(*command));
    SIZE_T bytes = 0;
    InitializeProcThreadAttributeList(NULL, 1, 0, &bytes);
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = bytes ? malloc(bytes) : NULL;
    if (!command || !attributes || handles[0] == INVALID_HANDLE_VALUE || handles[1] == INVALID_HANDLE_VALUE
        || handles[2] == INVALID_HANDLE_VALUE || !quote_arguments(argv, command, Y_WINDOWS_COMMAND_CAPACITY)
        || !InitializeProcThreadAttributeList(attributes, 1, 0, &bytes)) goto cleanup;
    if (UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                  handles, sizeof(handles), NULL, NULL)) {
        STARTUPINFOEXW startup = {0};
        startup.StartupInfo.cb = sizeof(startup);
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        startup.StartupInfo.hStdInput = handles[0];
        startup.StartupInfo.hStdOutput = handles[1];
        startup.StartupInfo.hStdError = handles[2];
        startup.lpAttributeList = attributes;
        PROCESS_INFORMATION child = {0};
        if (CreateProcessW(NULL, command, NULL, NULL, TRUE, EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW,
                           NULL, NULL, &startup.StartupInfo, &child)) {
            CloseHandle(child.hThread);
            DWORD wait = WaitForSingleObject(child.hProcess, (DWORD)timeout);
            if (wait == WAIT_TIMEOUT) {
                info[1] = 1;
                if (TerminateProcess(child.hProcess, 1)) wait = WaitForSingleObject(child.hProcess, INFINITE);
            }
            DWORD code;
            if (wait == WAIT_OBJECT_0 && GetExitCodeProcess(child.hProcess, &code)) {
                info[0] = info[1] ? -1 : (int64_t)code;
                status = capture(handles[1], out, out_size, info + 2, info + 4)
                         && capture(handles[2], err, err_size, info + 3, info + 5);
            }
            CloseHandle(child.hProcess);
        }
    }
    DeleteProcThreadAttributeList(attributes);
cleanup:
    free(attributes);
    free(command);
    for (size_t i = 0; i < 3; ++i)
        if (handles[i] != INVALID_HANDLE_VALUE) CloseHandle(handles[i]);
    return status;
}
#else
static int capture(FILE *file, unsigned char *data, size_t capacity, int64_t *size, int64_t *truncated) {
    if (fseek(file, 0, SEEK_SET) != 0) return 0;
    *size = (int64_t)fread(data, 1, capacity, file);
    *truncated = fgetc(file) != EOF;
    return !ferror(file);
}

static int64_t monotonic_ms(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
    return now.tv_sec * INT64_C(1000) + now.tv_nsec / 1000000;
}

static int run_child(char **argv, int64_t timeout, unsigned char *out, size_t out_size,
                     unsigned char *err, size_t err_size, int64_t *info) {
    int success = 0;
    FILE *output = tmpfile(), *errors = tmpfile();
    posix_spawn_file_actions_t actions;
    if (!output || !errors || posix_spawn_file_actions_init(&actions)) goto cleanup;
    pid_t child;
    int out_fd = fileno(output), err_fd = fileno(errors);
    int started = fcntl(out_fd, F_SETFD, FD_CLOEXEC) != -1 && fcntl(err_fd, F_SETFD, FD_CLOEXEC) != -1
        && !posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0)
        && !posix_spawn_file_actions_adddup2(&actions, out_fd, STDOUT_FILENO)
        && !posix_spawn_file_actions_adddup2(&actions, err_fd, STDERR_FILENO)
        && !posix_spawnp(&child, argv[0], &actions, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&actions);
    if (started) {
        int status;
        pid_t ready;
        int64_t start = monotonic_ms();
        for (;;) {
            ready = waitpid(child, &status, WNOHANG);
            if (ready == child || (ready == -1 && errno != EINTR)) break;
            int64_t clock = monotonic_ms();
            if (start == -1 || clock == -1 || clock - start >= timeout) {
                info[1] = 1;
                kill(child, SIGKILL);
                do { ready = waitpid(child, &status, 0); } while (ready < 0 && errno == EINTR);
                break;
            }
            struct timespec pause = {0, 5000000};
            nanosleep(&pause, NULL);
        }
        if (ready == child) {
            info[0] = info[1] ? -1 : WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status);
            success = capture(output, out, out_size, info + 2, info + 4)
                      && capture(errors, err, err_size, info + 3, info + 5);
        }
    }
cleanup:
    if (output) fclose(output);
    if (errors) fclose(errors);
    return success;
}
#endif

static unsigned char *destination(const int64_t *memory, int64_t address, size_t *count) {
    if (address < 0 || address > Y_MEMORY_SIZE - 3 || memory[address + 2] < 0) return NULL;
    *count = (size_t)memory[address + 2];
    return y_buffer_write_span(memory[address], memory[address + 1], memory[address + 2]);
}

int64_t y_process_run(int64_t *memory, YTextResolver resolve) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 6) return -1;
    const int64_t *args = memory + frame;
    int64_t base = args[0], count = args[1], timeout = args[2], result = args[5];
    if (count < 1 || count > Y_CHILD_ARGS || base < 0 || base > Y_MEMORY_SIZE - count
        || timeout < 1 || timeout > INT32_MAX || result < 0 || result > Y_MEMORY_SIZE - Y_CHILD_INFO)
        return -1;
    size_t out_size, err_size;
    unsigned char *out = destination(memory, args[3], &out_size);
    unsigned char *err = destination(memory, args[4], &err_size);
    if (!out || !err) return -1;
    char *argv[Y_CHILD_ARGS + 1] = {NULL};
    int64_t info[Y_CHILD_INFO] = {0};
    int success = make_arguments(memory + base, (size_t)count, argv, resolve)
        && run_child(argv, timeout, out, out_size, err, err_size, info);
    for (size_t i = 0; i < (size_t)count; ++i) free(argv[i]);
    if (!success) return -1;
    memcpy(memory + result, info, sizeof(info));
    return 0;
}
