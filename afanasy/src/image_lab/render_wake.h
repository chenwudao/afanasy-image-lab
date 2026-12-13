#pragma once
#ifdef LINUX
#include <cstdlib>
#include <string>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <poll.h>
#include <cstring>

namespace image_lab {
// A datagram is only a hint to poll the authenticated native queue.
// The normal heartbeat remains the fallback after a lost notification.
class RenderWake {
    int fd = -1;
    sockaddr_un address{};
public:
    explicit RenderWake(const std::string &name, bool listen = true) {
        const char *token = std::getenv("TILEFLOW_WAKE");
        if (!token || name.empty()) return;
        const auto key = std::string(token) + "." + name;
        if (key.size() >= sizeof(address.sun_path)) return;
        address.sun_family = AF_UNIX;
        std::memcpy(address.sun_path+1, key.data(), key.size());
        fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (fd >= 0 && listen && bind(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address))) {
            close(fd);
            fd = -1;
        }
    }
    RenderWake(const RenderWake&) = delete;
    RenderWake& operator=(const RenderWake&) = delete;
    ~RenderWake() { if (fd >= 0) close(fd); }
    bool enabled() const { return fd >= 0; }
    void notify() {
        if (enabled()) sendto(fd, "1", 1, MSG_DONTWAIT, reinterpret_cast<sockaddr*>(&address), sizeof(address));
    }
    void wait(int timeout,int completion=-1) {
        pollfd events[]={{fd,POLLIN,0},{completion,POLLIN,0}};
        if (poll(events, 2, timeout)>0 && (events[0].revents&POLLIN)) {
            char c;
            while (recv(fd, &c, 1, MSG_DONTWAIT)>0) {}
        }
    }
};
}
#endif
