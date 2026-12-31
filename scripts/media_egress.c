/* Process-scoped TCP destination filter for dynamically linked Linux FFmpeg.
 * Apply to the address actually passed to connect(), including HLS child
 * requests and redirects. This is not a sandbox for arbitrary executables.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <sys/socket.h>

static bool public_v4(uint32_t network_order) {
    uint32_t a = ntohl(network_order);
    switch (a >> 24) {
    case 0: case 10: case 127: return false;
    }
    return (a >> 24) < 224 &&
        (a >> 22) != (0x64400000U >> 22) &&  /* shared */
        (a >> 16) != 0xa9fe && (a >> 20) != 0xac1 &&
        (a >> 16) != 0xc0a8 &&
        (a >> 8) != 0xc00000 && (a >> 8) != 0xc00002 &&
        (a >> 8) != 0xc05863 && (a >> 15) != (0xc6120000U >> 15) &&
        (a >> 8) != 0xc63364 && (a >> 8) != 0xcb0071;
}

static bool public_v6(const struct in6_addr *a) {
    /* Only native global unicast. Reject transition addresses, ULA,
       link-local, mapped IPv4, documentation and protocol assignments. */
    uint32_t prefix = ntohl(a->s6_addr32[0]);
    return (prefix >> 29) == 1 && (prefix >> 16) != 0x2002 &&
        (prefix >> 23) != (0x20010000U >> 23) && prefix != 0x20010db8 &&
        (prefix >> 12) != 0x3fff0;
}

int connect(int fd, const struct sockaddr *addr, socklen_t len) {
    int (*next)(int, const struct sockaddr *, socklen_t) = dlsym(RTLD_NEXT, "connect");
    if (!next || !addr || len < sizeof(sa_family_t)) goto denied;
    if (addr->sa_family == AF_INET) {
        if (len < sizeof(struct sockaddr_in) ||
            !public_v4(((const struct sockaddr_in *)addr)->sin_addr.s_addr)) goto denied;
    } else if (addr->sa_family == AF_INET6) {
        if (len < sizeof(struct sockaddr_in6) ||
            !public_v6(&((const struct sockaddr_in6 *)addr)->sin6_addr)) goto denied;
    }
    return next(fd, addr, len);
denied:
    errno = EACCES;
    return -1;
}
