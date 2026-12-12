#pragma once

#include <cerrno>
#include <cstddef>
#include <sys/file.h>
#include <unistd.h>

namespace image_lab {
// Callers own a fresh descriptor for one record; closing it releases the lock.
// Some mounted host filesystems need an explicit seek under the writer lock.
inline bool appendRecord(int fd, const char *data, size_t length) {
    while (flock(fd, LOCK_EX) != 0) {
        if (errno != EINTR) return false;
    }
    if (lseek(fd, 0, SEEK_END) < 0) return false;
    while (length > 0) {
        ssize_t written = write(fd, data, length);
        if (written < 0 && errno == EINTR) continue;
        if (written <= 0) {
            if (written == 0) errno = EIO;
            return false;
        }
        data += written;
        length -= static_cast<size_t>(written);
    }
    return true;
}
}
