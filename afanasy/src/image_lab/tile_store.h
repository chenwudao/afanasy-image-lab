#pragma once

#include <cstdint>
#include <string>
#include <vector>
#include <memory>

namespace image_lab {
inline bool validOperation(const std::string &name) {
    return name == "gray" || name == "invert" || name == "gaussian" ||
           name == "sobel" || name == "median";
}

struct Tile {
    unsigned width, height, x, y, w, h;
    std::string operation;
    unsigned cols=0,rows=0;
    size_t bytes() const { return size_t(w) * h * 3; }
};

// Events use the host directory; all job payloads use the inode namespace.
void migrateCompleted(const std::string &key);
std::string jobDirectory(const std::string &key);
std::vector<unsigned char> source(const std::string &dir,const Tile &t);
Tile descriptor(const std::string &dir, int tile);
void stage(const std::string &dir, int tile, int attempt, const std::vector<unsigned char> &rgb);
struct Recovery {
    std::vector<bool> committed;
    std::vector<int> attempts;
    bool needsPng = false;
};
int reserveAttempt(const std::string &dir,int tile,int previous);
Recovery recover(const std::string &dir,unsigned tileCount);
void finishImage(const std::string &dir);
void crashCheckpoint(const char *point);
void commit(const std::string &dir, int tile, int attempt);
namespace output { struct Mapping; }
struct PendingTile {
    int tile,attempt;
    std::shared_ptr<output::Mapping> pixels;
};
void commitGroup(const std::string &dir, const std::vector<PendingTile> &group);
void event(const std::string &dir, int tile, int attempt, const std::string &state, int pid = 0, uint64_t dispatchSequence = 0, const std::string &worker = {}, const std::string &decision = {});
void observe(const std::string &key, int tile, int attempt, const std::string &state, uint64_t dispatchSequence = 0, int pid = 0, const std::string &worker = {}, const std::string &decision = {});
}
