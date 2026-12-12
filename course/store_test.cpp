#include "../afanasy/src/image_lab/tile_store.h"
#include "../afanasy/src/image_lab/inode_fs.h"
#include <cstdlib>
#include <iostream>
#include <fstream>
#include <sstream>
#include <set>
#include <sys/wait.h>
#include <unistd.h>
#include <stdexcept>
#include <system_error>
#include <sys/stat.h>
using image_lab::Bytes;
using image_lab::Disk;
static void expect(bool ok) { if (!ok) throw std::runtime_error("store assertion failed"); }

static void checkConcurrentEvents(const std::string &root) {
    constexpr int writers = 8, records = 64;
    int gate[2];
    expect(pipe(gate) == 0);
    std::vector<pid_t> children;
    for (int writer = 0; writer < writers; ++writer) {
        pid_t child = fork();
        expect(child >= 0);
        if (child == 0) {
            close(gate[1]);
            char unused;
            if (read(gate[0], &unused, 1) != 0) _exit(2);
            close(gate[0]);
            for (int n = 0; n < records; ++n)
                image_lab::event(root, writer, 1, "started", getpid(), n, "writer");
            _exit(0);
        }
        children.push_back(child);
    }
    close(gate[0]);
    close(gate[1]);
    for (auto pid : children) {
        int status;
        expect(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    }
    std::ifstream stream(root + "/events.tsv");
    std::set<std::pair<int,int>> seen;
    std::string line;
    while (std::getline(stream, line)) {
        std::istringstream fields(line);
        long long timestamp;
        int writer, attempt, pid, n;
        std::string state, name, extra;
        expect(bool(fields >> timestamp >> writer >> attempt >> state >> pid >> n >> name));
        expect(!(fields >> extra) && timestamp > 0 && writer >= 0 && writer < writers);
        expect(pid == children[writer] && attempt == 1 && state == "started" && name == "writer");
        expect(n >= 0 && n < records && seen.emplace(writer,n).second);
    }
    expect(seen.size() == writers * records);
}

static void checkInodePressure(const std::string &root, const std::string &resultPath) {
    const auto originalNames = Disk().list("/");
    const auto originalPng = Disk().read(resultPath);
    const uint32_t freeBlocks = Disk().freeBlocks();
    expect(freeBlocks > 0);
    { Disk d(true); d.mkdir("/pressure"); d.save(); }

    std::vector<std::string> emptyFiles;
    for (unsigned i = 0; i < 32; ++i) { // This image has 32 inodes including root.
        const auto path = "/pressure/" + std::to_string(i);
        try {
            Disk d(true);
            d.put(path, {});
            d.save();
            emptyFiles.push_back(path);
        } catch (const std::system_error &e) {
            expect(e.code().value() == ENOSPC);
            expect(!Disk().exists(path));
            break;
        }
    }
    expect(!emptyFiles.empty() && emptyFiles.size() < 32);
    expect(Disk().list("/pressure").size() == emptyFiles.size());
    expect(Disk().freeBlocks() == freeBlocks && Disk().read(resultPath) == originalPng);
    const auto backup = root + "/full-inodes.img";
    Disk::backup(backup);

    { Disk d(true); d.erase(emptyFiles.back()); d.save(); }
    { Disk d(true); d.put("/pressure/retry", {7}); d.save(); }
    expect(Disk().read("/pressure/retry") == Bytes{7});
    expect(Disk().freeBlocks() == freeBlocks - 1);
    {
        Disk d(true);
        d.erase("/pressure/retry");
        for (size_t i = 0; i + 1 < emptyFiles.size(); ++i) d.erase(emptyFiles[i]);
        d.erase("/pressure");
        d.save();
    }
    expect(Disk().freeBlocks() == freeBlocks && Disk().list("/") == originalNames);
    expect(Disk().read(resultPath) == originalPng);

    const auto restored = root + "/restored";
    expect(mkdir(restored.c_str(), 0700) == 0);
    Disk::restore(backup, restored);
    expect(setenv("IMAGE_LAB_ROOT", restored.c_str(), 1) == 0);
    expect(Disk().exists(emptyFiles.back()) && !Disk().exists("/pressure/retry"));
    expect(Disk().list("/pressure").size() == emptyFiles.size());
    expect(Disk().freeBlocks() == freeBlocks && Disk().read(resultPath) == originalPng);
    expect(setenv("IMAGE_LAB_ROOT", root.c_str(), 1) == 0);
}

int main(int argc, char **argv) {
    if (argc!=2) return 2;
    setenv("IMAGE_LAB_ROOT",argv[1],1);
    const std::string base="/test";
    {
        Disk d(true,true,32);
        d.mkdir(base); d.mkdir(base+"/nested");
        d.put(base+"/nested/item",{1,2,3});
        d.put(base+"/manifest",{'3',' ','2',' ','2',' ','i','n','v','e','r','t'});
        d.put(base+"/tile-1.attempt-1",{'x'});
        d.save();
    }
    try { image_lab::commit(base,1,1); return 1; }
    catch (const std::runtime_error &) {}
    expect(!Disk().exists(base+"/tile-1.rgb"));
    Bytes pixels{9,8,7,6,5,4};
    image_lab::stage(base,1,2,pixels);
    image_lab::commit(base,1,2);
    image_lab::commit(base,1,2);
    image_lab::stage(base,1,1,{1,1,1,1,1,1});
    image_lab::commit(base,1,1);
    expect(Disk().read(base+"/tile-1.rgb")==pixels);
    image_lab::stage(base,0,1,Bytes(12,42));
    { Disk d(true); d.put("/fill",Bytes(size_t(d.freeBlocks())*4092,0)); d.save(); }
    { // At zero free data blocks there is still a free inode for an empty file.
        Disk d(true);
        expect(d.freeBlocks()==0);
        d.put("/empty",{}); d.save();
        expect(d.exists("/empty") && d.freeBlocks()==0);
        d.erase("/empty"); d.save();
    }
    try { image_lab::commit(base,0,1); return 1; }
    catch (const std::system_error &e) { expect(e.code().value()==ENOSPC); }
    {
        Disk d;
        expect(!d.exists(base+"/tile-0.rgb") && !d.exists(base+"/result.png"));
        expect(d.read(base+"/tile-1.rgb")==pixels && d.exists(base+"/tile-0.attempt-1"));
    }
    { Disk d(true); d.erase("/fill"); d.save(); }
    image_lab::commit(base,0,1);
    expect(Disk().size(base+"/result.png")>8);
    uint32_t free=Disk().freeBlocks();
    try {
        Disk d(true);
        d.put(base+"/nested/item", Bytes(size_t(free+1)*4092,7));
        d.save();
        return 1;
    } catch (const std::system_error &e) { expect(e.code().value()==ENOSPC); }
    expect(Disk().read(base+"/nested/item")==Bytes({1,2,3}));
    expect(Disk().freeBlocks()==free);
    { Disk d(true); d.erase(base+"/nested/item"); d.erase(base+"/nested"); d.save(); }
    expect(Disk().freeBlocks()==free+1);
    {
        // Keep one writer handle through multiple checkpoints and recycle the
        // same first free block. A hit must never return the former inode's bytes.
        Disk d(true);
        d.put("/old",{19,20,21}); d.save();
        expect(d.read("/old")==Bytes({19,20,21}));
        d.erase("/old"); d.save();
        d.put("/new",{33,34,35}); d.save();
        expect(d.read("/new")==Bytes({33,34,35}));
        expect(d.readRows("/new",1,3,2,1)==Bytes({34,35}));
    }
    checkConcurrentEvents(argv[1]);
    std::cout << "PASS eight concurrent event writers, 512 unique complete records\n";
    checkInodePressure(argv[1],base+"/result.png");
    std::cout << "PASS inode reopen, nested paths, reclamation, partial write, independent data/inode ENOSPC, "
                 "retry, preserved backup and duplicate commit\n";
}
