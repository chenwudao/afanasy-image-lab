#include "tile_store.h"
#include "append_record.h"
#include "inode_fs.h"
#include "png_output.h"
#include "shared_output.h"
#include <png.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <sstream>
#include <csignal>
#include <limits>
#include <system_error>
#include <stdexcept>
#include <sys/stat.h>
#include <unistd.h>

namespace image_lab {
namespace {
void check(bool ok, const std::string &what) {
    if (!ok) throw std::runtime_error(what);
}
std::string prefix(const std::string &dir, int tile) {
    check(tile >= 0, "invalid tile number");
    return dir + "/tile-" + std::to_string(tile);
}
class File {
public:
    explicit File(int handle): fd(handle) { check(fd >= 0, std::strerror(errno)); }
    ~File() { close(fd); }
    File(const File &) = delete;
    int fd;
};

}
std::string jobDirectory(const std::string &key) {
    const char *root = std::getenv("IMAGE_LAB_ROOT");
    check(root && *root == '/', "IMAGE_LAB_ROOT must be an absolute path");
    check(key.size() == 32 && key.find_first_not_of("0123456789abcdef") == std::string::npos, "invalid job key");
    return std::string(root) + "/" + key;
}
static Tile describe(const Bytes &manifest, int tile) {
    Tile t{};
    unsigned side = 0;
    std::istringstream in(std::string(manifest.begin(),manifest.end()));
    check(bool(in >> t.width >> t.height >> side >> t.operation), "invalid manifest");
    check(t.width && t.height && t.width <= 65535 && t.height <= 65535 && side && side <= 4096, "invalid dimensions");
    check(validOperation(t.operation), "invalid operation");
    unsigned cols = (t.width + side - 1) / side;
    t.cols=cols;
    t.rows=(t.height+side-1)/side;
    std::string priority;
    if (in>>priority>>t.cols>>t.rows) {
        check(t.cols && t.rows && t.cols<=t.width && t.rows<=t.height &&
              uint64_t(t.cols)*t.rows<=4096 && tile>=0 && unsigned(tile)<t.cols*t.rows,"invalid grid");
        auto x=tile%t.cols,y=tile/t.cols;
        t.x=x*t.width/t.cols; t.y=y*t.height/t.rows;
        t.w=(x+1)*t.width/t.cols-t.x; t.h=(y+1)*t.height/t.rows-t.y;
        return t;
    }
    t.cols=cols;
    t.rows=(t.height+side-1)/side;
    check(tile >= 0 && unsigned(tile) / cols < (t.height + side - 1) / side, "tile outside image");
    t.x = (unsigned(tile) % cols) * side;
    t.y = (unsigned(tile) / cols) * side;
    t.w = std::min(side, t.width - t.x);
    t.h = std::min(side, t.height - t.y);
    return t;
}
static std::string imageDir(const std::string &dir) {
    return "/" + dir.substr(dir.rfind('/')+1);
}
Tile descriptor(const std::string &dir,int tile) {
    return describe(Disk().read(imageDir(dir)+"/manifest"),tile);
}
Bytes source(const std::string &dir,const Tile &t) {
    return Disk().readRows(imageDir(dir)+"/source.rgb",(uint64_t(t.y)*t.width+t.x)*3,
                           size_t(t.width)*3,size_t(t.w)*3,t.h);
}

static Bytes attemptTable(Disk &disk,const std::string &base) {
    auto path=base+"/attempts.bin";
    Bytes values=disk.exists(path) ? disk.read(path) : Bytes{};
    check(values.size()%sizeof(int32_t)==0,"invalid attempt table");
    return values;
}
static int attemptAt(const Bytes &values,unsigned tile) {
    int32_t attempt=0;
    if (tile<values.size()/sizeof(attempt))
        std::memcpy(&attempt,values.data()+size_t(tile)*sizeof(attempt),sizeof(attempt));
    return attempt;
}
static void discardStages(Disk &disk,const std::string &base,int tile) {
    auto stem="tile-"+std::to_string(tile)+".attempt-";
    for (const auto &name:disk.list(base))
        if (name.compare(0,stem.size(),stem)==0) disk.erase(base+"/"+name);
}
int reserveAttempt(const std::string &dir,int tile,int previous) {
    Disk disk(true);
    auto base=imageDir(dir);
    describe(disk.read(base+"/manifest"),tile);
    check(!disk.exists(prefix(base,tile)+".rgb"),"tile already committed");
    auto values=attemptTable(disk,base);
    int previousAttempt=std::max(previous,attemptAt(values,tile));
    check(previousAttempt<std::numeric_limits<int32_t>::max(),"attempt counter exhausted");
    int32_t next=previousAttempt+1;
    size_t offset=size_t(tile)*sizeof(next);
    if (offset+sizeof(next)>values.size()) values.resize(offset+sizeof(next));
    std::memcpy(values.data()+offset,&next,sizeof(next));
    discardStages(disk,base,tile);
    disk.put(base+"/attempts.bin",values);
    disk.save();
    return next;
}

void stage(const std::string &dir, int tile, int attempt, const Bytes &rgb) {
    Disk disk(true);
    auto base=imageDir(dir);
    check(rgb.size()==describe(disk.read(base+"/manifest"),tile).bytes(),"incorrect tile payload length");
    int current=attemptAt(attemptTable(disk,base),tile);
    if (current) check(current==attempt && !disk.exists(prefix(base,tile)+".rgb"),"stale worker attempt");
    disk.put(prefix(base,tile)+".attempt-"+std::to_string(attempt),rgb);
    disk.save();
}

static Bytes encodeCanvas(const Tile &first,const Bytes &canvas,uint32_t freeBlocks);
static Bytes assemble(Disk &disk,const std::string &base,const Bytes &manifest,unsigned count) {
    Tile first=describe(manifest,0);
    const bool baseline = std::getenv("TILEFLOW_PROFILE") && std::getenv("TILEFLOW_REFERENCE_PNG");
    const bool single = !baseline && count == 1 && first.width == first.w && first.height == first.h;
    Bytes canvas(single ? 0 : size_t(first.width)*first.height*3);
    for (unsigned i=0;i<count;++i) {
        Tile t=describe(manifest,i);
        Bytes rgb=disk.read(prefix(base,i)+".rgb");
        check(rgb.size()==t.bytes(),"incorrect committed tile length");
        if (single) {
            canvas.swap(rgb);
            break;
        }
        for (unsigned row=0;row<t.h;++row) {
            size_t dst=(size_t(t.y+row)*t.width+t.x)*3;
            std::copy_n(rgb.data()+size_t(row)*t.w*3,t.w*3,canvas.data()+dst);
        }
    }
    return encodeCanvas(first,canvas,disk.freeBlocks());
}
static Bytes encodeCanvas(const Tile &first,const Bytes &canvas,uint32_t freeBlocks) {
    const bool baseline = std::getenv("TILEFLOW_PROFILE") && std::getenv("TILEFLOW_REFERENCE_PNG");
    png_image img{};
    img.version=PNG_IMAGE_VERSION; img.width=first.width; img.height=first.height; img.format=PNG_FORMAT_RGB;
    // A size query encodes the whole image. Use libpng's documented bound instead.
    size_t length=PNG_IMAGE_PNG_SIZE_MAX(img);
    if (baseline) {
        length = 0;
        check(png_image_write_to_memory(&img,nullptr,&length,0,canvas.data(),0,nullptr)!=0,"PNG sizing failed");
    }
    Bytes png(length);
    const char *setting = std::getenv("TILEFLOW_PNG");
    const std::string mode = setting ? setting : "compact";
    if (!baseline && mode!="compact" && length<=uint64_t(freeBlocks)*4092) {
        if (mode=="store" || (mode=="auto" && noisy(canvas))) {
            PngBuffer out{png.data(),length,0};
            if (encodeStored(img,canvas,out)) {
                png.resize(out.used);
                return png;
            }
        }
        img.flags |= PNG_IMAGE_FLAG_FAST;
    }
    check(png_image_write_to_memory(&img,png.data(),&length,0,canvas.data(),0,nullptr)!=0,"PNG encoding failed");
    png.resize(length);
    return png;
}

// The writer is the only publisher. No running worker maps a previously
// committed tile. Recheck the reservation after encoding outside the disk lock.
void commitGroup(const std::string &dir,const std::vector<PendingTile> &group) {
    const auto base=imageDir(dir);
    Bytes manifest, canvas, png;
    Tile first{};
    uint32_t freeBlocks=0;
    uint64_t start=0,assembled=0;
    auto validate=[&](Disk &disk) {
        const auto attempts=attemptTable(disk,base);
        for (const auto &item:group) {
            check(item.attempt>0 && attemptAt(attempts,item.tile)==item.attempt,
                  "stale shared output");
            check(!disk.exists(prefix(base,item.tile)+".rgb"),"tile already published");
            check(item.pixels && item.pixels->size==describe(manifest,item.tile).bytes(),
                  "shared output extent mismatch");
        }
    };
    {
        Disk snapshot;
        start=snapshot.metricTimeNs();
        manifest=snapshot.read(base+"/manifest");
        first=describe(manifest,0);
        validate(snapshot);
        const auto total=first.cols*first.rows;
        std::vector<const unsigned char *> blocks(total,nullptr);
        freeBlocks=snapshot.freeBlocks();
        for (const auto &item:group) {
            check(!blocks[item.tile],"duplicate result in batch");
            blocks[item.tile]=item.pixels->data;
            auto need=(item.pixels->size+4091)/4092;
            freeBlocks=freeBlocks>need?freeBlocks-need:0;
        }
        bool last=true;
        for(unsigned i=0;i<total;++i)
            if(!blocks[i] && !snapshot.exists(prefix(base,i)+".rgb")) { last=false; break; }
        if(last) {
            canvas.resize(size_t(first.width)*first.height*3);
            for(unsigned i=0;i<total;++i) {
                Tile t=describe(manifest,i);
                Bytes saved;
                const auto *src=blocks[i];
                if(!src) {
                    saved=snapshot.read(prefix(base,i)+".rgb");
                    check(saved.size()==t.bytes(),"corrupt saved tile");
                    src=saved.data();
                }
                for(unsigned y=0;y<t.h;y++)
                    std::memcpy(canvas.data()+3*(size_t(t.y+y)*t.width+t.x),
                                src+3*size_t(y)*t.w,3*t.w);
            }
        }
    }
    if(!canvas.empty()) {
        crashCheckpoint("before-stitch");
        png=encodeCanvas(first,canvas,freeBlocks);
    }
    Disk disk(true);
    assembled=disk.metricTimeNs();
    check(disk.read(base+"/manifest")==manifest,"manifest changed");
    validate(disk);
    for(const auto &item:group)
        disk.putBuffer(prefix(base,item.tile)+".rgb",item.pixels->data,item.pixels->size);
    if(!png.empty()) disk.put(base+"/result.png",png);
    crashCheckpoint("before-publish");
    disk.save();
    if(!png.empty()) disk.recordFinalImage(base,start,assembled);
    crashCheckpoint("after-publish");
}

static void publishImage(Disk &disk, const std::string &base, const Bytes &manifest,
                         unsigned count, int lastTile = -1, int attempt = 0) {
    const uint64_t started = disk.metricTimeNs();
    uint64_t assembled;
    try {
        auto png = assemble(disk, base, manifest, count);
        assembled = disk.metricTimeNs();
        disk.put(base + "/result.png", png);
    } catch (const std::system_error &e) {
        if (lastTile < 0 || e.code().value() != ENOSPC) throw;
        // Leave a full-disk commit staged and retryable before releasing the writer lock.
        disk.discardChanges();
        const auto stem = prefix(base, lastTile);
        disk.rename(stem + ".rgb", stem + ".attempt-" + std::to_string(attempt));
        disk.save();
        throw;
    }
    disk.save();
    disk.recordFinalImage(base, started, assembled);
}

void migrateCompleted(const std::string &key) {
    const std::string legacy=jobDirectory(key), base="/"+key;
    Disk disk(true,true);
    if (disk.exists(base+"/result.png")) return;
    auto load=[&legacy](const std::string &name) {
        std::ifstream in(legacy+"/"+name,std::ios::binary);
        check(in.is_open(),"missing legacy job file");
        Bytes bytes((std::istreambuf_iterator<char>(in)),{});
        check(!in.bad(),"legacy file read failed");
        return bytes;
    };
    disk.mkdir(base);
    auto manifest=load("manifest");
    auto first=describe(manifest,0);
    auto source=load("source.rgb");
    check(source.size()==size_t(first.width)*first.height*3,"invalid legacy input size");
    disk.put(base+"/manifest",manifest);
    disk.put(base+"/source.rgb",source);
    for (const std::string suffix:{"png","jpg"}) {
        auto name="original."+suffix;
        if (access((legacy+"/"+name).c_str(),F_OK)==0) disk.put(base+"/"+name,load(name));
    }
    unsigned count=first.cols*first.rows;
    for (unsigned i=0;i<count;++i) {
        auto name="tile-"+std::to_string(i)+".rgb";
        auto rgb=load(name);
        check(rgb.size()==describe(manifest,i).bytes(),"incomplete legacy tile");
        disk.put(base+"/"+name,rgb);
    }
    publishImage(disk,base,manifest,count);
}

static unsigned countTiles(const Bytes &manifest) {
    auto t=describe(manifest,0);
    return t.cols*t.rows;
}

void crashCheckpoint(const char *point) {
    const char *selected=std::getenv("IMAGE_LAB_TEST_CRASH_POINT");
    if (!selected || std::strcmp(selected,point)!=0) return;
    const char *marker=std::getenv("IMAGE_LAB_TEST_CRASH_MARKER");
    check(marker && *marker,"missing crash test marker");
    if (access(marker,F_OK)==0) return; // Fire only once across supervised restarts.
    File markerFile(open(marker,O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC,0600));
    raise(SIGSTOP); // The integration test verifies the state then kills afserver.
}

Recovery recover(const std::string &dir,unsigned tileCount) {
    Disk disk;
    auto base=imageDir(dir);
    auto manifest=disk.read(base+"/manifest");
    check(countTiles(manifest)==tileCount,"Afanasy and image tile counts differ");
    auto attempts=attemptTable(disk,base);
    Recovery result;
    for (unsigned i=0;i<tileCount;++i) {
        auto path=prefix(base,i)+".rgb";
        bool exists=disk.exists(path);
        if (exists) check(disk.size(path)==describe(manifest,i).bytes(),"invalid committed tile");
        result.committed.push_back(exists);
        result.attempts.push_back(attemptAt(attempts,i));
    }
    result.needsPng=!disk.exists(base+"/result.png") &&
        std::all_of(result.committed.begin(),result.committed.end(),[](bool value){return value;});
    return result;
}

void finishImage(const std::string &dir) {
    Disk disk(true);
    auto base=imageDir(dir);
    if (disk.exists(base+"/result.png")) return;
    auto manifest=disk.read(base+"/manifest");
    publishImage(disk,base,manifest,countTiles(manifest));
}

void commit(const std::string &dir, int tile, int attempt) {
    Disk disk(true);
    auto base=imageDir(dir);
    auto manifest=disk.read(base+"/manifest");
    auto t=describe(manifest,tile);
    auto final=prefix(base,tile)+".rgb";
    auto staged=prefix(base,tile)+".attempt-"+std::to_string(attempt);
    if (disk.exists(final)) {
        check(disk.size(final)==t.bytes(),"invalid committed tile");
        if (disk.exists(staged)) { disk.erase(staged); disk.save(); }
        return;
    }
    int current=attemptAt(attemptTable(disk,base),tile);
    if (current) check(current==attempt,"stale result");
    check(disk.size(staged)==t.bytes(),"partial staged tile");
    disk.rename(staged,final);
    auto first=describe(manifest,0);
    unsigned total=first.cols*first.rows;
    auto names=disk.list(base);
    size_t committed=std::count_if(names.begin(),names.end(),[](const std::string &n) {
        return n.compare(0,5,"tile-")==0 && n.size()>4 && n.compare(n.size()-4,4,".rgb")==0;
    });
    disk.save();
    if (committed!=total) return;

    crashCheckpoint("before-stitch");
    publishImage(disk,base,manifest,total,tile,attempt);
}
void event(const std::string &dir, int tile, int attempt, const std::string &state, int pid, uint64_t dispatchSequence, const std::string &worker, const std::string &decision) {
    auto now = std::chrono::system_clock::now().time_since_epoch();
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(now).count();
    std::ostringstream line;
    line << ms << '\t' << tile << '\t' << attempt << '\t' << state << '\t' << pid << '\t' << dispatchSequence;
    if (!worker.empty()) {
        line << '\t';
        for (char ch : worker)
            line << (ch == '\t' || ch == '\n' || ch == '\r' ? ' ' : ch);
    }
    if (!decision.empty()) line << '\t' << decision;
    line << '\n';
    auto record = line.str();
    File log(open((dir+"/events.tsv").c_str(), O_WRONLY | O_CREAT | O_APPEND, 0600));
    if (!appendRecord(log.fd,record.data(),record.size()))
        throw std::system_error(errno, std::generic_category(), "append event log");
    // Wall time is for the UI. WSL time corrections must not distort benchmarks.
    if (std::getenv("TILEFLOW_PROFILE") || std::getenv("TILEFLOW_ONLINE")) {
        const auto stamp = std::chrono::steady_clock::now().time_since_epoch();
        const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(stamp).count();
        auto sample = std::to_string(ns) + record.substr(record.find('\t'));
        int trace=open((dir+"/profile.tsv").c_str(), O_WRONLY | O_CREAT | O_APPEND, 0600);
        const bool ok=trace>=0 && appendRecord(trace,sample.data(),sample.size());
        if (trace>=0) close(trace);
        if (!ok && std::getenv("TILEFLOW_PROFILE"))
            throw std::runtime_error("append profile log");
    }
}
void observe(const std::string &key, int tile, int attempt, const std::string &state, uint64_t sequence, int pid, const std::string &worker, const std::string &decision) {
    try { event(jobDirectory(key),tile,attempt,state,pid,sequence,worker,decision); }
    catch (const std::exception &e) { std::cerr << "image event: " << e.what() << '\n'; }
}
}
