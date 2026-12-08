#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"
#include "native_text.h"
#include "native_foreign_text.h"

#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>
#else
#include <curl/curl.h>
#include <pthread.h>
#include <time.h>
#endif

typedef struct YHttpResponse {
    int64_t handle;
    struct YHttpResponse *next;
#ifdef _WIN32
    HINTERNET session, connection, request;
    DWORD timeout;
    int64_t remaining;
#else
    CURL *easy;
    CURLM *multi;
    struct curl_slist *headers;
    unsigned char *upload;
    char *header_data;
    size_t header_size;
    unsigned char chunk[CURL_MAX_WRITE_SIZE];
    size_t used, cursor;
    int paused, complete, failed, received_headers, timeout;
#endif
} YHttpResponse;

static _Thread_local YHttpResponse *responses;
static _Thread_local int cleanup_registered;

static void release_response(YHttpResponse *response) {
#ifdef _WIN32
    if (response->request) WinHttpCloseHandle(response->request);
    if (response->connection) WinHttpCloseHandle(response->connection);
    if (response->session) WinHttpCloseHandle(response->session);
#else
    if (response->multi && response->easy) curl_multi_remove_handle(response->multi, response->easy);
    if (response->easy) curl_easy_cleanup(response->easy);
    if (response->multi) curl_multi_cleanup(response->multi);
    curl_slist_free_all(response->headers);
    free(response->upload);
    free(response->header_data);
#endif
    free(response);
}

static void cleanup_responses(void) {
    while (responses) {
        YHttpResponse *response = responses;
        responses = response->next;
        release_response(response);
    }
}

static char *text_copy(int64_t handle, YTextResolver resolve) {
    YTextView text;
    if (!resolve(handle, &text) || text.bytes > 65536 || memchr(text.data, 0, text.bytes)) return NULL;
    char *copy = malloc(text.bytes + 1);
    if (copy) {
        memcpy(copy, text.data, text.bytes);
        copy[text.bytes] = 0;
    }
    return copy;
}

static int equal_header(const char *text, size_t size, const char *expected) {
    if (size != strlen(expected)) return 0;
    for (size_t index = 0; index < size; ++index) {
        char value = text[index];
        if (value >= 'A' && value <= 'Z') value += 'a' - 'A';
        if (value != expected[index]) return 0;
    }
    return 1;
}

static int valid_field_name(const char *name, size_t size) {
    if (!size) return 0;
    for (size_t index = 0; index < size; ++index) {
        unsigned char c = (unsigned char)name[index];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || strchr("!#$%&'*+-.^_`|~", c))) return 0;
    }
    return 1;
}

static int valid_header(const char *line) {
    const char *colon = strchr(line, ':');
    if (!colon) return 0;
    size_t length = (size_t)(colon - line);
    if (!valid_field_name(line, length)) return 0;
    if (equal_header(line, length, "host") || equal_header(line, length, "content-length")
        || equal_header(line, length, "transfer-encoding") || equal_header(line, length, "connection")) return 0;
    for (const unsigned char *p = (const unsigned char *)colon + 1; *p; ++p)
        if ((*p < 32 && *p != '\t') || *p > 126) return 0;
    return 1;
}

#ifdef _WIN32
static wchar_t *wide_text(const char *text) {
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, NULL, 0);
    wchar_t *result = count > 0 ? malloc((size_t)count * sizeof(*result)) : NULL;
    if (result) MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, result, count);
    return result;
}

static int append_header(YHttpResponse *response, char *line) {
    wchar_t *wide = wide_text(line);
    if (!wide) return 0;
    int okay = WinHttpAddRequestHeaders(response->request, wide, (DWORD)-1,
                                        WINHTTP_ADDREQ_FLAG_ADD | WINHTTP_ADDREQ_FLAG_REPLACE);
    free(wide);
    return okay;
}

static int initialize(YHttpResponse *response, const char *url, int method, int timeout) {
    response->timeout = (DWORD)timeout;
    wchar_t *wide = wide_text(url);
    if (!wide) return 0;
    URL_COMPONENTS parts = {0};
    parts.dwStructSize = sizeof(parts);
    parts.dwHostNameLength = parts.dwUrlPathLength = parts.dwExtraInfoLength = (DWORD)-1;
    parts.dwUserNameLength = parts.dwPasswordLength = (DWORD)-1;
    int okay = 0;
    if (WinHttpCrackUrl(wide, 0, 0, &parts) && parts.dwHostNameLength
        && !parts.dwUserNameLength && !parts.dwPasswordLength
        && (parts.nScheme == INTERNET_SCHEME_HTTP || parts.nScheme == INTERNET_SCHEME_HTTPS)) {
        wchar_t *host = malloc(((size_t)parts.dwHostNameLength + 1) * sizeof(*host));
        size_t path_size = (size_t)parts.dwUrlPathLength + parts.dwExtraInfoLength + 2;
        wchar_t *path = calloc(path_size, sizeof(*path));
        if (host && path) {
            memcpy(host, parts.lpszHostName, parts.dwHostNameLength * sizeof(*host));
            host[parts.dwHostNameLength] = 0;
            size_t used = parts.dwUrlPathLength;
            if (used) memcpy(path, parts.lpszUrlPath, used * sizeof(*path));
            else path[used++] = L'/';
            if (parts.dwExtraInfoLength)
                memcpy(path + used, parts.lpszExtraInfo, parts.dwExtraInfoLength * sizeof(*path));
            wchar_t *fragment = wcschr(path, L'#');
            if (fragment) *fragment = 0;
            response->session = WinHttpOpen(L"Y HTTP", WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                                            WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
            if (response->session && WinHttpSetTimeouts(response->session, timeout, timeout, timeout, timeout))
                response->connection = WinHttpConnect(response->session, host, parts.nPort, 0);
            if (response->connection)
                response->request = WinHttpOpenRequest(response->connection, method ? L"POST" : L"GET", path,
                    NULL, WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                    parts.nScheme == INTERNET_SCHEME_HTTPS ? WINHTTP_FLAG_SECURE : 0);
            DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
            DWORD limit = (DWORD)timeout;
            okay = response->request && WinHttpSetOption(response->request, WINHTTP_OPTION_REDIRECT_POLICY,
                                                          &redirect, sizeof(redirect))
                && WinHttpSetOption(response->request, WINHTTP_OPTION_RECEIVE_TIMEOUT, &limit, sizeof(limit))
                && WinHttpSetOption(response->request, WINHTTP_OPTION_RECEIVE_RESPONSE_TIMEOUT, &limit, sizeof(limit));
        }
        free(host);
        free(path);
    }
    free(wide);
    return okay;
}

static int64_t response_length(HINTERNET request, DWORD status) {
    // These statuses have no message body. Transfer-Encoding, when present,
    // takes precedence over Content-Length for the transport framing.
    if (status < 200 || status == 204 || status == 304) return -1;
    DWORD bytes = 0;
    if (WinHttpQueryHeaders(request, WINHTTP_QUERY_TRANSFER_ENCODING, WINHTTP_HEADER_NAME_BY_INDEX,
                            NULL, &bytes, WINHTTP_NO_HEADER_INDEX)
        || GetLastError() != ERROR_WINHTTP_HEADER_NOT_FOUND) return -1;

    wchar_t length[32];
    bytes = sizeof(length);
    if (!WinHttpQueryHeaders(request, WINHTTP_QUERY_CONTENT_LENGTH, WINHTTP_HEADER_NAME_BY_INDEX,
                             length, &bytes, WINHTTP_NO_HEADER_INDEX)) return -1;
    if (length[0] < L'0' || length[0] > L'9') return -1;
    int64_t value = 0;
    for (const wchar_t *cursor = length; *cursor; ++cursor) {
        if (*cursor < L'0' || *cursor > L'9') return -1;
        int digit = *cursor - L'0';
        if (value > (INT64_MAX - digit) / 10) return -1;
        value = value * 10 + digit;
    }
    return value;
}

static int send_request(YHttpResponse *response, int method, const unsigned char *body, size_t count) {
    ULONGLONG started = GetTickCount64();
    if (!WinHttpSendRequest(response->request, WINHTTP_NO_ADDITIONAL_HEADERS, 0,
                            method && count ? (void *)body : WINHTTP_NO_REQUEST_DATA,
                            method ? (DWORD)count : 0, method ? (DWORD)count : 0, 0)
        || !WinHttpReceiveResponse(response->request, NULL)
        || GetTickCount64() - started > response->timeout) return -1;
    DWORD status = 0, size = sizeof(status);
    if (!WinHttpQueryHeaders(response->request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             WINHTTP_HEADER_NAME_BY_INDEX, &status, &size, WINHTTP_NO_HEADER_INDEX)) return -1;
    response->remaining = response_length(response->request, status);
    return (int)status;
}

static int64_t read_body(YHttpResponse *response, unsigned char *destination, size_t capacity) {
    DWORD count = 0;
    ULONGLONG started = GetTickCount64();
    if (!WinHttpReadData(response->request, destination, (DWORD)capacity, &count)
        || GetTickCount64() - started > response->timeout) return -1;
    if (response->remaining >= 0) {
        if ((count == 0 && response->remaining > 0) || (int64_t)count > response->remaining) return -1;
        response->remaining -= count;
    }
    return count;
}

static int64_t read_header(YHttpResponse *response, const char *name) {
    wchar_t *wide = wide_text(name);
    if (!wide) return -1;
    DWORD bytes = 0;
    int64_t owner = -1;
    if (!WinHttpQueryHeaders(response->request, WINHTTP_QUERY_CUSTOM, wide, NULL, &bytes, WINHTTP_NO_HEADER_INDEX)) {
        DWORD error = GetLastError();
        if (error == ERROR_WINHTTP_HEADER_NOT_FOUND) owner = 0;
        if (error == ERROR_INSUFFICIENT_BUFFER && bytes <= 65536) {
            wchar_t *value = malloc(bytes);
            if (value && WinHttpQueryHeaders(response->request, WINHTTP_QUERY_CUSTOM, wide,
                                             value, &bytes, WINHTTP_NO_HEADER_INDEX))
                owner = y_copy_host_text(value);
            free(value);
        }
    }
    free(wide);
    return owner;
}
#else
static pthread_once_t curl_once = PTHREAD_ONCE_INIT;
static CURLcode curl_ready;
static void initialize_curl(void) { curl_ready = curl_global_init(CURL_GLOBAL_DEFAULT); }

static size_t bytes_received(char *source, size_t size, size_t count, void *context) {
    YHttpResponse *response = context;
    size_t bytes = size * count;
    if (response->used != response->cursor) {
        response->paused = 1;
        return CURL_WRITEFUNC_PAUSE;
    }
    if (bytes > sizeof(response->chunk)) return 0;
    memcpy(response->chunk, source, bytes);
    response->cursor = 0;
    response->used = bytes;
    return bytes;
}

static size_t header_received(char *source, size_t size, size_t count, void *context) {
    YHttpResponse *response = context;
    size_t length = size * count;
    long status = 0;
    if (length >= 5 && !memcmp(source, "HTTP/", 5)) {
        response->header_size = 0;
        return length;
    }
    if (length == 2 && source[0] == '\r' && source[1] == '\n') {
        if (!curl_easy_getinfo(response->easy, CURLINFO_RESPONSE_CODE, &status) && status >= 200)
            response->received_headers = 1;
        return length;
    }
    if (response->received_headers || length > 65536 - response->header_size) return length;
    size_t total = response->header_size + length;
    char *data = realloc(response->header_data, total);
    if (!data) return 0;
    memcpy(data + response->header_size, source, length);
    response->header_data = data;
    response->header_size = total;
    return length;
}

static int append_header(YHttpResponse *response, char *line) {
    struct curl_slist *headers = curl_slist_append(response->headers, line);
    if (!headers) return 0;
    response->headers = headers;
    return 1;
}

static int initialize(YHttpResponse *response, const char *url, int method, int timeout) {
    pthread_once(&curl_once, initialize_curl);
    if (curl_ready != CURLE_OK) return 0;
    response->easy = curl_easy_init();
    response->multi = curl_multi_init();
    response->timeout = timeout;
    if (!response->easy || !response->multi) return 0;
    CURL *easy = response->easy;
#if LIBCURL_VERSION_NUM >= 0x075500
    CURLcode protocols = curl_easy_setopt(easy, CURLOPT_PROTOCOLS_STR, "http,https");
#else
    CURLcode protocols = curl_easy_setopt(easy, CURLOPT_PROTOCOLS, (long)(CURLPROTO_HTTP | CURLPROTO_HTTPS));
#endif
    return !protocols && !curl_easy_setopt(easy, CURLOPT_URL, url)
        && !curl_easy_setopt(easy, CURLOPT_DISALLOW_USERNAME_IN_URL, 1L)
        && !curl_easy_setopt(easy, CURLOPT_NOSIGNAL, 1L)
        && !curl_easy_setopt(easy, CURLOPT_SUPPRESS_CONNECT_HEADERS, 1L)
        && !curl_easy_setopt(easy, CURLOPT_CONNECTTIMEOUT_MS, (long)timeout)
        && !curl_easy_setopt(easy, CURLOPT_WRITEFUNCTION, bytes_received)
        && !curl_easy_setopt(easy, CURLOPT_WRITEDATA, response)
        && !curl_easy_setopt(easy, CURLOPT_HEADERFUNCTION, header_received)
        && !curl_easy_setopt(easy, CURLOPT_HEADERDATA, response)
        && !curl_easy_setopt(easy, CURLOPT_POST, (long)method);
}

static int64_t monotonic_ms(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
    return now.tv_sec * INT64_C(1000) + now.tv_nsec / 1000000;
}

static int advance(YHttpResponse *response, int headers) {
    int running = 0;
    int64_t started = monotonic_ms();
    if (response->paused) {
        response->paused = 0;
        if (curl_easy_pause(response->easy, CURLPAUSE_CONT) != CURLE_OK) response->failed = 1;
    }
    while (!response->failed && !response->complete) {
        if (curl_multi_perform(response->multi, &running) != CURLM_OK) break;
        int messages;
        CURLMsg *message;
        while ((message = curl_multi_info_read(response->multi, &messages))) {
            if (message->msg == CURLMSG_DONE) {
                response->complete = 1;
                response->failed = message->data.result != CURLE_OK;
            }
        }
        if ((headers && response->received_headers) || response->cursor < response->used || response->complete)
            return !response->failed;
        int64_t now = monotonic_ms();
        int64_t remaining = started + response->timeout - now;
        if (!running || started < 0 || now < 0 || remaining <= 0) break;
        if (curl_multi_poll(response->multi, NULL, 0, (int)remaining, NULL) != CURLM_OK) break;
    }
    response->failed = !response->complete || response->failed;
    return !response->failed;
}

static int send_request(YHttpResponse *response, int method, const unsigned char *body, size_t count) {
    if (method) {
        if (count) {
            response->upload = malloc(count);
            if (!response->upload) return -1;
            memcpy(response->upload, body, count);
        }
        if (curl_easy_setopt(response->easy, CURLOPT_POSTFIELDS, count ? (const char *)response->upload : "")
            || curl_easy_setopt(response->easy, CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)count)) return -1;
    }
    long status = 0;
    if (curl_easy_setopt(response->easy, CURLOPT_HTTPHEADER, response->headers)
        || curl_multi_add_handle(response->multi, response->easy) || !advance(response, 1)
        || curl_easy_getinfo(response->easy, CURLINFO_RESPONSE_CODE, &status)) return -1;
    return (int)status;
}

static int64_t read_body(YHttpResponse *response, unsigned char *destination, size_t capacity) {
    if (response->cursor == response->used && !advance(response, 0)) return -1;
    size_t available = response->used - response->cursor;
    if (capacity > available) capacity = available;
    memcpy(destination, response->chunk + response->cursor, capacity);
    response->cursor += capacity;
    return (int64_t)capacity;
}

static int64_t read_header(YHttpResponse *response, char *name) {
    for (char *p = name; *p; ++p) if (*p >= 'A' && *p <= 'Z') *p += 'a' - 'A';
    if (!response->header_size) return 0;
    const char *line = response->header_data, *end = line + response->header_size;
    while (line < end) {
        const char *next = memchr(line, '\n', (size_t)(end - line));
        if (!next) next = end;
        const char *colon = memchr(line, ':', (size_t)(next - line));
        if (colon && equal_header(line, (size_t)(colon - line), name)) {
            const char *first = colon + 1, *last = next;
            if (last > first && last[-1] == '\r') --last;
            while (first < last && (*first == ' ' || *first == '\t')) ++first;
            while (first < last && (last[-1] == ' ' || last[-1] == '\t')) --last;
            return y_owned_text_from_utf8(first, (size_t)(last - first));
        }
        line = next < end ? next + 1 : end;
    }
    return 0;
}
#endif

int64_t y_http_open(int64_t *memory, YTextResolver resolve) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 6) return -1;
    const int64_t *args = memory + frame;
    int64_t method = args[0], timeout = args[3], status_out = args[5];
    if (method < 0 || method > 1 || timeout < 1 || timeout > INT32_MAX
        || status_out < 0 || status_out >= Y_MEMORY_SIZE) return -1;
    size_t count;
    const unsigned char *body = y_buffer_view(memory, args[4], &count);
    char *url = text_copy(args[1], resolve), *headers = text_copy(args[2], resolve);
    YHttpResponse *response = calloc(1, sizeof(*response));
    int64_t handle = -1;
    if (!response || !body || !url || !headers) goto cleanup;
    for (const unsigned char *p = (const unsigned char *)url; *p; ++p)
        if (*p < 33 || *p == 127) goto cleanup;
    if (!initialize(response, url, (int)method, (int)timeout)) goto cleanup;
    for (char *line = headers; *line; ) {
        char *next = strchr(line, '\n');
        if (next) *next++ = 0;
        if (line[0] && (!valid_header(line) || !append_header(response, line))) goto cleanup;
        if (!next) break;
        line = next;
    }
    int status = send_request(response, (int)method, body, count);
    if (status < 100 || status > 599) goto cleanup;
    if (!cleanup_registered) {
        int registered = y_in_worker() ? y_register_worker_cleanup(cleanup_responses)
                                       : atexit(cleanup_responses) == 0;
        if (!registered) goto cleanup;
        cleanup_registered = 1;
    }
    handle = y_allocate_host_handle(0);
    if (handle < 0) goto cleanup;
    memory[status_out] = status;
    response->handle = handle;
    response->next = responses;
    responses = response;
    response = NULL;
cleanup:
    if (response) release_response(response);
    free(url);
    free(headers);
    return handle;
}

static YHttpResponse **response_slot(int64_t handle) {
    YHttpResponse **slot = &responses;
    while (*slot && (*slot)->handle != handle) slot = &(*slot)->next;
    return slot;
}

int64_t y_http_read(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 2) return -1;
    YHttpResponse *response = *response_slot(memory[frame]);
    int64_t address = memory[frame + 1];
    if (!response || address < 0 || address > Y_MEMORY_SIZE - 3) return -1;
    const int64_t *span = memory + address;
    unsigned char *destination = y_buffer_write_span(span[0], span[1], span[2]);
    if (!destination || span[2] <= 0) return -1;
    return read_body(response, destination, (size_t)span[2]);
}

int64_t y_http_header(const int64_t *memory, YTextResolver resolve) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 2) return -1;
    YHttpResponse *response = *response_slot(memory[frame]);
    if (!response) return -1;
    char *name = text_copy(memory[frame + 1], resolve);
    int64_t owner = -1;
    if (name && valid_field_name(name, strlen(name))) owner = read_header(response, name);
    free(name);
    return owner;
}

int64_t y_http_close(const int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame >= Y_MEMORY_SIZE) return -1;
    YHttpResponse **slot = response_slot(memory[frame]);
    if (!*slot) return -1;
    YHttpResponse *response = *slot;
    *slot = response->next;
    release_response(response);
    return 0;
}
