#pragma once

#include "tile_store.h"
#include <cerrno>
#include <cstring>
#include <cstdlib>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace image_lab {
namespace shared_input {
struct Handle {
    int fd;
    ~Handle() { if (fd >= 0) close(fd); }
};

// The web service hands out immutable memfds. A miss or a broker restart is safe:
// source.rgb was committed before the job was sent to the scheduler.
inline bool readRegion(const char *address, const std::string &key, const Tile &region,
                       std::vector<unsigned char> &output) {
    sockaddr_un endpoint{};
    const size_t length = std::strlen(address);
    if (!length || length >= sizeof(endpoint.sun_path)) return false;
    endpoint.sun_family = AF_UNIX;
    std::memcpy(endpoint.sun_path+1, address, length);
    Handle client{socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0)};
    if (client.fd < 0) return false;
    timeval timeout{0, 200000};
    if (setsockopt(client.fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
        setsockopt(client.fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) ||
        connect(client.fd, reinterpret_cast<sockaddr*>(&endpoint),
                offsetof(sockaddr_un, sun_path)+1+length)) return false;
    ucred peer{};
    socklen_t size = sizeof(peer);
    if (getsockopt(client.fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) || peer.uid != geteuid())
        return false;
    if (send(client.fd, key.data(), key.size(), MSG_NOSIGNAL) != ssize_t(key.size())) return false;
    char tag;
    iovec data{&tag,1};
    alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))]{};
    msghdr msg{};
    msg.msg_iov = &data;
    msg.msg_iovlen = 1;
    msg.msg_control = control;
    msg.msg_controllen = sizeof(control);
    if (recvmsg(client.fd, &msg, MSG_CMSG_CLOEXEC) != 1) return false;
    const auto *header = CMSG_FIRSTHDR(&msg);
    if (!header || header->cmsg_level != SOL_SOCKET || header->cmsg_type != SCM_RIGHTS ||
        header->cmsg_len != CMSG_LEN(sizeof(int))) return false;
    Handle source{-1};
    std::memcpy(&source.fd, CMSG_DATA(header), sizeof(int));
    const size_t bytes = size_t(region.width)*region.height*3;
    struct stat st{};
    const int seals = fcntl(source.fd, F_GET_SEALS);
    const int required = F_SEAL_WRITE | F_SEAL_SHRINK | F_SEAL_GROW;
    if (seals < 0 || (seals & required) != required || fstat(source.fd,&st) ||
        st.st_size != off_t(bytes)) return false;
    output.resize(region.bytes());
    void *mapped = mmap(nullptr, bytes, PROT_READ, MAP_SHARED, source.fd, 0);
    if (mapped == MAP_FAILED) return false;
    for (unsigned y=0; y<region.h; ++y) {
        const size_t offset = (size_t(region.y+y)*region.width+region.x)*3;
        std::memcpy(output.data()+size_t(y)*region.w*3,
                    static_cast<const unsigned char *>(mapped)+offset, size_t(region.w)*3);
    }
    munmap(mapped,bytes);
    return true;
}
}
}
