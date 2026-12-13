#pragma once
#ifdef LINUX
#include <sys/socket.h>
#include <sys/wait.h>
#include <spawn.h>
#include <unistd.h>
#include <cerrno>
#include <string>
#include <chrono>
#include <csignal>
#include <cstdlib>

namespace image_lab {
// One sequential channel per render. Only the render can address this child.
// Acknowledgement means "staged"; the scheduler alone publishes a tile.
class Resident {
    int channel = -1;
    pid_t child = 0;
    bool busy = false;
    std::chrono::steady_clock::time_point deadline;

    void reset() {
        const char *root = std::getenv("IMAGE_LAB_ROOT");
        if (child>0 && root) unlink((std::string(root)+"/resident-"+std::to_string(child)).c_str());
        if (channel >= 0) close(channel);
        channel = -1;
        child = 0;
        busy = false;
    }
    bool spawn() {
        int pair[2];
        if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)) return false;
        posix_spawn_file_actions_t actions;
        if (posix_spawn_file_actions_init(&actions)) {
            close(pair[0]); close(pair[1]); return false;
        }
        char name[] = "af-image-worker", flag[] = "--resident";
        char *argv[] = {name, flag, nullptr};
        pid_t pid = 0;
        int error = posix_spawn_file_actions_adddup2(&actions, pair[1], STDIN_FILENO);
#ifdef __GLIBC_PREREQ
#if __GLIBC_PREREQ(2,34)
        if (!error) error = posix_spawn_file_actions_addclosefrom_np(&actions, 3);
#endif
#endif
        if (!error) error = posix_spawnp(&pid, name, &actions, nullptr, argv, environ);
        posix_spawn_file_actions_destroy(&actions);
        close(pair[1]);
        if (error) { close(pair[0]); return false; }
        channel = pair[0];
        child = pid;
        return true;
    }
public:
    ~Resident() { discard(); }
    void discard() {
        if (child > 0) {
            kill(child, SIGKILL);
            while (waitpid(child, nullptr, 0) < 0 && errno == EINTR) {}
        }
        reset();
    }
    int readyFd() const { return busy ? channel : -1; }
    void reapIdle() {
        if (!busy && child > 0 && waitpid(child, nullptr, WNOHANG) == child) reset();
    }
    pid_t start(const std::string &request) {
        if (busy) return 0;
        reapIdle();
        if (!child && !spawn()) return 0;
        if (send(channel,request.data(),request.size(),MSG_NOSIGNAL) != ssize_t(request.size())) {
            discard();
            return 0;
        }
        busy = true;
        deadline = std::chrono::steady_clock::now() + std::chrono::seconds(120);
        return child;
    }
    // Match waitpid(WNOHANG) for TaskProcess, including real signal status.
    pid_t poll(int &status) {
        const pid_t pid = child;
        unsigned char reply;
        auto got = recv(channel,&reply,1,MSG_DONTWAIT);
        if (got == 1) {
            busy = false;
            status = reply ? 256 : 0;
            if (reply) discard();
            return pid;
        }
        if (got < 0 && (errno == EAGAIN || errno == EINTR)
            && std::chrono::steady_clock::now() < deadline) return 0;
        if (waitpid(pid,&status,WNOHANG)==pid) {
            reset();
            if (!status) status = 256;
        } else {
            discard();
            status = 256;
        }
        return pid;
    }
};
inline Resident &resident() { static Resident slot; return slot; }
}
#endif
