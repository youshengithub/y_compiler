#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "native_runtime.h"
#include <limits.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET YSocket;
typedef int YSocketLength;
typedef WSAPOLLFD YPollSlot;
#define Y_POLL_READ POLLRDNORM
#define Y_POLL_WRITE POLLWRNORM
#define Y_INVALID_SOCKET INVALID_SOCKET
#define Y_SOCKET_CLOSE closesocket
#define Y_SEND_FLAGS 0
#define Y_SHUTDOWN_SEND SD_SEND
#else
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
typedef int YSocket;
typedef socklen_t YSocketLength;
typedef struct pollfd YPollSlot;
#define Y_POLL_READ POLLIN
#define Y_POLL_WRITE POLLOUT
#define Y_INVALID_SOCKET (-1)
#define Y_SOCKET_CLOSE close
#define Y_SEND_FLAGS MSG_NOSIGNAL
#define Y_SHUTDOWN_SEND SHUT_WR
#endif

enum { NETWORK_CHUNK = 2048, MAX_DATAGRAM = 65535 };
enum { Y_TCP_STREAM, Y_TCP_LISTENER, Y_UDP };

typedef struct YConnection {
    int64_t handle;
    YSocket socket;
    int kind;
    int read_timeout;
    int write_timeout;
    int nonblocking;
    struct YConnection *next;
} YConnection;

static _Thread_local YConnection *connections;
static _Thread_local int ready;

static YConnection **connection_slot(int64_t handle) {
    YConnection **slot = &connections;
    while (*slot && (*slot)->handle != handle) slot = &(*slot)->next;
    return slot;
}

static void cleanup_network(void) {
    while (connections) {
        YConnection *current = connections;
        connections = current->next;
        Y_SOCKET_CLOSE(current->socket);
        free(current);
    }
#ifdef _WIN32
    WSACleanup();
#endif
}

static int initialize_network(void) {
    if (ready) return 1;
#ifdef _WIN32
    WSADATA data;
    if (WSAStartup(MAKEWORD(2, 2), &data) != 0) return 0;
#endif
    int registered = y_in_worker() ? y_register_worker_cleanup(cleanup_network)
                                   : atexit(cleanup_network) == 0;
    if (!registered) {
        cleanup_network();
        return 0;
    }
    ready = 1;
    return 1;
}

static int64_t register_socket(YSocket socket, int kind) {
    if (socket == Y_INVALID_SOCKET) return -1;
    YConnection *entry = malloc(sizeof(*entry));
    int64_t handle = entry ? y_allocate_host_handle(1) : -1;
    if (handle < 0) {
        free(entry);
        Y_SOCKET_CLOSE(socket);
        return -1;
    }
    *entry = (YConnection){.handle = handle, .socket = socket, .kind = kind, .next = connections};
    connections = entry;
    return entry->handle;
}

static int valid_span(int64_t start, int64_t length) {
    return length >= 0 && length <= Y_MEMORY_SIZE && start >= 0 && start <= Y_MEMORY_SIZE - length;
}

static int read_endpoint(const int64_t *memory, const int64_t *args,
                         struct sockaddr_storage *endpoint, YSocketLength *size) {
    int64_t start = args[0], length = args[1], port = args[2];
    if (length < 2 || length > 45 || !valid_span(start, length) || port < 0 || port > 65535)
        return 0;
    char text[46];
    int family = AF_INET;
    for (int64_t i = 0; i < length; ++i) {
        int64_t point = memory[start + i];
        if (point <= 0 || point > 127) return 0;
        if (point == ':') family = AF_INET6;
        text[i] = (char)point;
    }
    text[length] = 0;
    memset(endpoint, 0, sizeof *endpoint);
    if (family == AF_INET6) {
        struct sockaddr_in6 *ipv6 = (struct sockaddr_in6 *)endpoint;
        ipv6->sin6_family = AF_INET6;
        ipv6->sin6_port = htons((uint16_t)port);
        *size = sizeof *ipv6;
        return inet_pton(AF_INET6, text, &ipv6->sin6_addr) == 1;
    }
    struct sockaddr_in *ipv4 = (struct sockaddr_in *)endpoint;
    ipv4->sin_family = AF_INET;
    ipv4->sin_port = htons((uint16_t)port);
    *size = sizeof *ipv4;
    return inet_pton(AF_INET, text, &ipv4->sin_addr) == 1;
}

static int connect_for(YSocket stream, const struct sockaddr *endpoint, YSocketLength size,
                       int milliseconds) {
#ifdef _WIN32
    u_long nonblocking = 1;
    if (ioctlsocket(stream, FIONBIO, &nonblocking) != 0) return -1;
    int connected = connect(stream, endpoint, size);
    if (connected != 0) {
        if (WSAGetLastError() != WSAEWOULDBLOCK) return -1;
        fd_set writable, error;
        FD_ZERO(&writable);
        FD_ZERO(&error);
        FD_SET(stream, &writable);
        FD_SET(stream, &error);
        struct timeval timeout = {milliseconds / 1000, (milliseconds % 1000) * 1000};
        int status = select(0, NULL, &writable, &error, &timeout);
        if (status <= 0) return status == 0 ? -2 : -1;
        if (FD_ISSET(stream, &error)) return -1;
    }
    nonblocking = 0;
    if (ioctlsocket(stream, FIONBIO, &nonblocking) != 0) return -1;
#else
    int flags = fcntl(stream, F_GETFL, 0);
    if (flags < 0 || fcntl(stream, F_SETFL, flags | O_NONBLOCK) < 0) return -1;
    int connected = connect(stream, endpoint, size);
    if (connected != 0) {
        if (errno != EINPROGRESS) return -1;
        struct timespec started;
        if (clock_gettime(CLOCK_MONOTONIC, &started) != 0) return -1;
        struct pollfd event = {stream, POLLOUT, 0};
        int remaining = milliseconds;
        for (;;) {
            int status = poll(&event, 1, remaining);
            if (status == 0) return -2;
            if (status > 0) break;
            if (errno != EINTR) return -1;
            struct timespec now;
            if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -1;
            int64_t nanoseconds = (int64_t)(now.tv_sec - started.tv_sec) * 1000000000 +
                                  now.tv_nsec - started.tv_nsec;
            int64_t elapsed = nanoseconds / 1000000;
            if (elapsed >= milliseconds) return -2;
            remaining = milliseconds - (int)elapsed;
        }
    }
    if (fcntl(stream, F_SETFL, flags) < 0) return -1;
#endif
    int error_status = 0;
    YSocketLength length = sizeof error_status;
#ifdef _WIN32
    int queried = getsockopt(stream, SOL_SOCKET, SO_ERROR, (char *)&error_status, &length);
#else
    int queried = getsockopt(stream, SOL_SOCKET, SO_ERROR, &error_status, &length);
#endif
    return queried == 0 && error_status == 0 ? 0 : -1;
}

static int64_t open_connection(const int64_t *memory, const int64_t *args, int kind, int timeout) {
    if ((kind == Y_TCP_STREAM && args[2] == 0) || !initialize_network()) return -1;
    struct sockaddr_storage endpoint;
    YSocketLength size;
    if (!read_endpoint(memory, args, &endpoint, &size)) return -1;
    int type = kind == Y_UDP ? SOCK_DGRAM : SOCK_STREAM;
    int protocol = kind == Y_UDP ? IPPROTO_UDP : IPPROTO_TCP;
    YSocket stream = socket(endpoint.ss_family, type, protocol);
    if (stream == Y_INVALID_SOCKET) return -1;
    int status;
    if (kind == Y_TCP_STREAM) {
        status = timeout < 0 ? connect(stream, (struct sockaddr *)&endpoint, size)
                             : connect_for(stream, (struct sockaddr *)&endpoint, size, timeout);
    } else {
        status = bind(stream, (struct sockaddr *)&endpoint, size);
        if (status == 0 && kind == Y_TCP_LISTENER) status = listen(stream, 16);
    }
    if (status != 0) {
        Y_SOCKET_CLOSE(stream);
        return status == -2 ? -2 : -1;
    }
    return register_socket(stream, kind);
}

static int would_block(void) {
#ifdef _WIN32
    return WSAGetLastError() == WSAEWOULDBLOCK;
#else
    return errno == EAGAIN || errno == EWOULDBLOCK;
#endif
}

static int write_status(const YConnection *entry, int status) {
    if (status >= 0) return status;
    if ((entry->nonblocking || entry->write_timeout) && would_block()) return -2;
#ifdef _WIN32
    if (!entry->nonblocking && entry->write_timeout && WSAGetLastError() == WSAETIMEDOUT) return -2;
#endif
    return -1;
}

static int read_stream(const YConnection *entry, char *data, int count) {
    int received = recv(entry->socket, data, count, 0);
    if (received < 0 && entry->nonblocking && would_block()) return -2;
    return received;
}

static int64_t transfer(YConnection *entry, int64_t *cells, int64_t count, int write) {
    if (count == 0) return 0;
    char bytes[NETWORK_CHUNK];
    int chunk = count > NETWORK_CHUNK ? NETWORK_CHUNK : (int)count;
    if (write) {
        for (int64_t i = 0; i < count; ++i) {
            if (cells[i] < 0 || cells[i] > 255) return -1;
            if (i < chunk) bytes[i] = (char)(unsigned char)cells[i];
        }
        return write_status(entry, send(entry->socket, bytes, chunk, Y_SEND_FLAGS));
    }
    int received = read_stream(entry, bytes, chunk);
    for (int i = 0; i < received; ++i) cells[i] = (unsigned char)bytes[i];
    return received;
}

static int wait_readable(YSocket socket, int timeout) {
#ifdef _WIN32
    WSAPOLLFD event = {socket, POLLRDNORM, 0};
    return WSAPoll(&event, 1, timeout);
#else
    struct pollfd event = {socket, POLLIN, 0};
    return poll(&event, 1, timeout);
#endif
}

int64_t y_tcp_read_packed(int64_t handle, unsigned char *output, int count, int timeout) {
    YConnection *entry = *connection_slot(handle);
    if (!entry || entry->kind != Y_TCP_STREAM) return -1;
    if (!count) return 0;
    int budget = timeout < 0 ? entry->read_timeout : timeout;
    if (timeout >= 0 || budget) {
        int ready = wait_readable(entry->socket, budget);
        if (ready <= 0) return ready == 0 ? -2 : -1;
    }
    return read_stream(entry, (char *)output, count);
}

int64_t y_tcp_write_packed(int64_t handle, const unsigned char *input, int count) {
    YConnection *entry = *connection_slot(handle);
    if (!entry || entry->kind != Y_TCP_STREAM) return -1;
    if (!count) return 0;
    return write_status(entry, send(entry->socket, (const char *)input, count, Y_SEND_FLAGS));
}

static int64_t connect_host(const int64_t *memory, const int64_t *args) {
    enum { MAX_HOST = 253 };
    int64_t start = args[0], length = args[1], port = args[2];
    if (length < 1 || length > MAX_HOST || !valid_span(start, length)
        || port < 1 || port > 65535)
        return -1;
    char name[MAX_HOST + 1];
    for (int64_t i = 0; i < length; ++i) {
        int64_t point = memory[start + i];
        if (!((point >= 'A' && point <= 'Z') || (point >= 'a' && point <= 'z')
              || (point >= '0' && point <= '9') || point == '.' || point == '-'))
            return -1;
        name[i] = (char)point;
    }
    name[length] = 0;
    if (!initialize_network()) return -1;

    struct addrinfo hints = {0}, *options;
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;
    if (getaddrinfo(name, NULL, &hints, &options) != 0) return -1;
    YSocket connected = Y_INVALID_SOCKET;
    for (struct addrinfo *option = options; option; option = option->ai_next) {
        if (option->ai_family == AF_INET)
            ((struct sockaddr_in *)option->ai_addr)->sin_port = htons((uint16_t)port);
        else if (option->ai_family == AF_INET6)
            ((struct sockaddr_in6 *)option->ai_addr)->sin6_port = htons((uint16_t)port);
        else
            continue;
        YSocket next = socket(option->ai_family, option->ai_socktype, option->ai_protocol);
        if (next == Y_INVALID_SOCKET) continue;
        if (connect(next, option->ai_addr, (YSocketLength)option->ai_addrlen) == 0) {
            connected = next;
            break;
        }
        Y_SOCKET_CLOSE(next);
    }
    freeaddrinfo(options);
    return register_socket(connected, Y_TCP_STREAM);
}

static int64_t set_write_timeout(YConnection *entry, int64_t milliseconds) {
    if (entry->kind == Y_TCP_LISTENER || milliseconds < 0 || milliseconds > INT_MAX) return -1;
#ifdef _WIN32
    DWORD option = (DWORD)milliseconds;
    int status = setsockopt(entry->socket, SOL_SOCKET, SO_SNDTIMEO, (const char *)&option, sizeof option);
#else
    struct timeval option = {.tv_sec = milliseconds / 1000, .tv_usec = milliseconds % 1000 * 1000};
    int status = setsockopt(entry->socket, SOL_SOCKET, SO_SNDTIMEO, &option, sizeof option);
#endif
    if (status != 0) return -1;
    entry->write_timeout = milliseconds > 0;
    return 0;
}

static int64_t set_nonblocking(YConnection *entry, int64_t enabled) {
    if (entry->kind != Y_TCP_STREAM || (enabled != 0 && enabled != 1)) return -1;
#ifdef _WIN32
    u_long mode = (u_long)enabled;
    if (ioctlsocket(entry->socket, FIONBIO, &mode) != 0) return -1;
#else
    int flags = fcntl(entry->socket, F_GETFL);
    if (flags < 0 || fcntl(entry->socket, F_SETFL, enabled ? flags | O_NONBLOCK : flags & ~O_NONBLOCK) != 0)
        return -1;
#endif
    entry->nonblocking = (int)enabled;
    return 0;
}

static int endpoint_text(const struct sockaddr_storage *endpoint,
                         char text[INET6_ADDRSTRLEN], uint16_t *port) {
    const void *address;
    if (endpoint->ss_family == AF_INET) {
        const struct sockaddr_in *ipv4 = (const struct sockaddr_in *)endpoint;
        address = &ipv4->sin_addr;
        *port = ntohs(ipv4->sin_port);
    } else if (endpoint->ss_family == AF_INET6) {
        const struct sockaddr_in6 *ipv6 = (const struct sockaddr_in6 *)endpoint;
        address = &ipv6->sin6_addr;
        *port = ntohs(ipv6->sin6_port);
    } else {
        return -1;
    }
    if (!inet_ntop(endpoint->ss_family, address, text, INET6_ADDRSTRLEN)) return -1;
    return (int)strlen(text);
}

static int64_t describe_endpoint(YConnection *entry, int64_t *memory, const int64_t *args, int peer) {
    int64_t start = args[1], capacity = args[2], port_index = args[3];
    if (capacity < 1 || !valid_span(start, capacity)) return -2;
    if (!valid_span(port_index, 1) || (peer && entry->kind != Y_TCP_STREAM)) return -1;
    struct sockaddr_storage endpoint;
    YSocketLength length = sizeof(endpoint);
    int found = peer ? getpeername(entry->socket, (struct sockaddr *)&endpoint, &length)
                     : getsockname(entry->socket, (struct sockaddr *)&endpoint, &length);
    if (found != 0) return -1;

    char text[INET6_ADDRSTRLEN];
    uint16_t port;
    int size = endpoint_text(&endpoint, text, &port);
    if (size < 0) return -1;
    if (size >= capacity) return -2;
    for (int i = 0; i <= size; ++i) memory[start + i] = (unsigned char)text[i];
    memory[port_index] = port;
    return size;
}

static int overlapping(int64_t a, int64_t a_size, int64_t b, int64_t b_size) {
    return a_size && b_size && a < b + b_size && b < a + a_size;
}

static int64_t datagram_send(YConnection *entry, const int64_t *memory, const int64_t *args) {
    int64_t start = args[1], count = args[2];
    if (count > MAX_DATAGRAM || !valid_span(start, count) || args[5] == 0) return -1;
    struct sockaddr_storage endpoint;
    YSocketLength length;
    if (!read_endpoint(memory, args + 3, &endpoint, &length)) return -1;
    char bytes[MAX_DATAGRAM];
    for (int64_t i = 0; i < count; ++i) {
        int64_t point = memory[start + i];
        if (point < 0 || point > 255) return -1;
        bytes[i] = (char)(unsigned char)point;
    }
    return write_status(entry, sendto(entry->socket, bytes, (int)count, Y_SEND_FLAGS,
                                      (struct sockaddr *)&endpoint, length));
}

static int64_t datagram_receive(YConnection *entry, int64_t *memory, const int64_t *args) {
    int64_t start = args[1], capacity = args[2], address = args[3], address_capacity = args[4], port_index = args[5];
    if (capacity > MAX_DATAGRAM || !valid_span(start, capacity) || address_capacity < 1 ||
        !valid_span(address, address_capacity) || !valid_span(port_index, 1) ||
        overlapping(start, capacity, address, address_capacity) ||
        overlapping(start, capacity, port_index, 1) || overlapping(address, address_capacity, port_index, 1))
        return -1;
    if (entry->read_timeout) {
        int ready = wait_readable(entry->socket, entry->read_timeout);
        if (ready <= 0) return ready == 0 ? -2 : -1;
    }
    char bytes[MAX_DATAGRAM];
    struct sockaddr_storage endpoint;
    YSocketLength length = sizeof(endpoint);
    int count = recvfrom(entry->socket, bytes, sizeof bytes, 0, (struct sockaddr *)&endpoint, &length);
    if (count < 0) return -1;

    char text[INET6_ADDRSTRLEN];
    uint16_t port;
    int size = endpoint_text(&endpoint, text, &port);
    if (size < 0) return -1;
    if (count > capacity || size >= address_capacity) return -3;
    for (int i = 0; i < count; ++i) memory[start + i] = (unsigned char)bytes[i];
    for (int i = 0; i <= size; ++i) memory[address + i] = (unsigned char)text[i];
    memory[port_index] = port;
    return count;
}

static int64_t wait_sockets(int64_t *memory, const int64_t *args) {
    enum { MAX_SLOTS = 64, WAIT_READ = 1, WAIT_WRITE = 2 };
    int64_t handles = args[0], interests = args[1], events = args[2], count = args[3], timeout = args[4];
    if (count < 1 || count > MAX_SLOTS || timeout < 0 || timeout > INT_MAX
        || !valid_span(handles, count) || !valid_span(interests, count) || !valid_span(events, count)
        || overlapping(handles, count, events, count) || overlapping(interests, count, events, count))
        return -1;
    YPollSlot slots[MAX_SLOTS];
    int mapping[MAX_SLOTS];
    int active = 0;
    for (int i = 0; i < count; ++i) {
        int64_t mask = memory[interests + i];
        if (!mask) continue;
        YConnection *entry = *connection_slot(memory[handles + i]);
        if (!entry || mask < WAIT_READ || mask > (WAIT_READ | WAIT_WRITE)
            || (entry->kind == Y_TCP_LISTENER && mask != WAIT_READ))
            return -1;
        short flags = (mask & WAIT_READ ? Y_POLL_READ : 0) | (mask & WAIT_WRITE ? Y_POLL_WRITE : 0);
        slots[active] = (YPollSlot){entry->socket, flags, 0};
        mapping[active++] = i;
    }
    if (!active) return -1;
#ifdef _WIN32
    int status = WSAPoll(slots, (ULONG)active, (int)timeout);
#else
    int status = poll(slots, (nfds_t)active, (int)timeout);
#endif
    if (status < 0) return -1;
    for (int i = 0; i < active; ++i)
        if (slots[i].revents & POLLNVAL) return -1;
    memset(memory + events, 0, (size_t)count * sizeof *memory);
    int delivered = 0;
    for (int i = 0; i < active; ++i) {
        short flags = slots[i].revents;
        if (flags & (POLLERR | POLLHUP)) flags |= slots[i].events;
        int mask = (flags & Y_POLL_READ ? WAIT_READ : 0) | (flags & Y_POLL_WRITE ? WAIT_WRITE : 0);
        mask &= memory[interests + mapping[i]];
        memory[events + mapping[i]] = mask;
        if (mask) ++delivered;
    }
    return delivered;
}

int64_t y_network_call(int64_t *memory, int64_t service) {
    static const unsigned char arities[] = {3, 3, 1, 3, 3, 1, 1, 2, 3, 1, 2, 4, 4, 3, 6, 6};
    int64_t frame = memory[Y_EBP];
    if (service == 119)
        return valid_span(frame, 5) ? wait_sockets(memory, memory + frame) : -1;
    int extended = service == 100 || service == 107 || service == 122;
    if (!extended && (service < 32 || service > 47)) return -1;
    int arity = service == 122 ? 2 : extended ? 4 : arities[service - 32];
    if (!valid_span(frame, arity)) return -1;
    const int64_t *args = memory + frame;
    if (service == 32) return open_connection(memory, args, Y_TCP_LISTENER, -1);
    if (service == 33) return open_connection(memory, args, Y_TCP_STREAM, -1);
    if (service == 45) return open_connection(memory, args, Y_UDP, -1);
    if (service == 40) return connect_host(memory, args);
    if (service == 107) {
        if (args[3] < 1 || args[3] > INT_MAX) return -1;
        return open_connection(memory, args, Y_TCP_STREAM, (int)args[3]);
    }

    YConnection **slot = connection_slot(args[0]);
    YConnection *entry = *slot;
    if (!entry) return -1;
    if (service == 46 || service == 47) {
        if (entry->kind != Y_UDP) return -1;
        return service == 46 ? datagram_send(entry, memory, args) : datagram_receive(entry, memory, args);
    }
    if (service == 42) return set_write_timeout(entry, args[1]);
    if (service == 122) return set_nonblocking(entry, args[1]);
    if (service == 43 || service == 44) return describe_endpoint(entry, memory, args, service == 43);
    if (service == 34) {
        if (entry->kind != Y_TCP_LISTENER) return -1;
        if (entry->read_timeout) {
            int readable = wait_readable(entry->socket, entry->read_timeout);
            if (readable <= 0) return readable == 0 ? -2 : -1;
        }
        return register_socket(accept(entry->socket, NULL, NULL), Y_TCP_STREAM);
    }
    if (service == 35 || service == 36 || service == 100) {
        if (entry->kind != Y_TCP_STREAM || !valid_span(args[1], args[2])) return -1;
        int64_t timeout = service == 100 ? args[3] : entry->read_timeout;
        if (timeout < 0 || timeout > INT_MAX) return -1;
        if (service != 36 && args[2] && (service == 100 || timeout)) {
            int ready = wait_readable(entry->socket, (int)timeout);
            if (ready <= 0) return ready == 0 ? -2 : -1;
        }
        return transfer(entry, memory + args[1], args[2], service == 36);
    }
    if (service == 37) {
        *slot = entry->next;
        int status = Y_SOCKET_CLOSE(entry->socket);
        free(entry);
        return status == 0 ? 0 : -1;
    }
    if (service == 39) {
        if (args[1] < 0 || args[1] > INT_MAX) return -1;
        entry->read_timeout = (int)args[1];
        return 0;
    }
    if (service == 41)
        return entry->kind == Y_TCP_STREAM && shutdown(entry->socket, Y_SHUTDOWN_SEND) == 0 ? 0 : -1;
    struct sockaddr_storage endpoint;
    YSocketLength length = sizeof(endpoint);
    if (getsockname(entry->socket, (struct sockaddr *)&endpoint, &length) != 0) return -1;
    if (endpoint.ss_family == AF_INET6)
        return ntohs(((struct sockaddr_in6 *)&endpoint)->sin6_port);
    return ntohs(((struct sockaddr_in *)&endpoint)->sin_port);
}
