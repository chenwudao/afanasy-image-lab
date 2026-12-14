#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace image_lab {
using Bytes = std::vector<unsigned char>;

struct CacheStats {
    uint64_t capacity = 0;
    uint64_t accesses = 0;
    uint64_t hits = 0;
    uint64_t dataPreads = 0;
    uint64_t metadataPreads = 0;
};

// A handle owns a shared/exclusive flock for the lifetime of one transaction.
// Dropping an unsaved transaction retains the previous namespace and bitmap.
class Disk {
public:
    explicit Disk(bool writer = false, bool create = false, uint32_t blocks = 262144);
    ~Disk();
    Disk(const Disk &) = delete;
    Disk &operator=(const Disk &) = delete;
    bool isDirectory(const std::string &path) const;
    bool exists(const std::string &path) const;
    uint64_t size(const std::string &path) const;
    Bytes read(const std::string &path) const;
    Bytes readRows(const std::string &path,uint64_t offset,size_t stride,size_t rowBytes,unsigned rows) const;
    uint32_t freeBlocks() const;
    uint32_t freeInodes() const;
    CacheStats cacheStats() const;
    // Optional storage instrumentation. Zero means timing is disabled.
    uint64_t metricTimeNs() const;
    void recordFinalImage(const std::string &jobPath, uint64_t start, uint64_t assembled);
    std::vector<std::string> list(const std::string &path) const;
    void mkdir(const std::string &path);
    void put(const std::string &path, const Bytes &data);
    void putBuffer(const std::string &path, const unsigned char *data, size_t size);
    void erase(const std::string &path);
    void rename(const std::string &from, const std::string &to);
    unsigned verify();
    std::string inventory() const;
    std::string allocation(const std::string &path) const;
    void save();
    void discardChanges();
    static void backup(const std::string &destination);
    static void restore(const std::string &backup, const std::string &destinationDirectory);
private:
    struct Impl;
    Impl *p;
};
}
