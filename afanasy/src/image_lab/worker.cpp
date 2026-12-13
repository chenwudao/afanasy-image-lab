#include "tile_store.h"
#include "shared_input.h"
#include "shared_output.h"
#include "neighborhood.h"
#ifdef IMAGE_LAB_CUDA
void cudaTile(const unsigned char *, unsigned char *, int, int, int, int, int, int, int);
#endif

#include <cstdlib>
#include <chrono>
#include <thread>
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <unistd.h>
#include <sys/prctl.h>
#include <csignal>
#include <sstream>
#include <sys/socket.h>
#include <sys/file.h>
#include <sys/resource.h>
#include <fcntl.h>

static std::string setting(const char *key) {
    const char *value = std::getenv(key);
    if (!value) throw std::runtime_error(std::string("missing ") + key);
    return value;
}

static void medianPixel(const unsigned char *input, unsigned char *out,
                        int stride, int rows, int x, int y) {
    unsigned char channels[3][9];
    int index = 0;
    for (int j = -1; j <= 1; ++j) {
        for (int i = -1; i <= 1; ++i) {
            int pixel = image_lab::bounded(y + j, rows) * stride + image_lab::bounded(x + i, stride);
            for (int c = 0; c < 3; ++c)
                channels[c][index] = input[3 * pixel + c];
            ++index;
        }
    }
    for (auto &values : channels) {
        std::nth_element(values, values + 4, values + 9);
        *out++ = values[4];
    }
}

static int calculate() {
    try {
        // A render daemon can die before reaping its calculation process.
        const auto parent=getppid();
        if (prctl(PR_SET_PDEATHSIG,SIGTERM) || parent!=getppid() || parent==1)
            throw std::runtime_error("render parent unavailable");
        auto dir = image_lab::jobDirectory(setting("IMAGE_JOB_KEY"));
        int tile = std::stoi(setting("AF_TASK_ID"));
        int attempt = std::stoi(setting("IMAGE_ATTEMPT"));
        auto t = image_lab::descriptor(dir,tile);
        image_lab::event(dir,tile,attempt,"started",getpid());
        if (const char *delay = std::getenv("IMAGE_DEMO_DELAY_MS")) {
            int ms = std::stoi(delay);
            if (ms < 0 || ms > 60000) throw std::runtime_error("invalid demo delay");
            std::this_thread::sleep_for(std::chrono::milliseconds(ms));
        }
        auto mark = [&](const char *name) {
            if (std::getenv("TILEFLOW_PROFILE")) image_lab::event(dir,tile,attempt,name,getpid());
        };
        auto loadRegion = [&](const image_lab::Tile &region) {
            const char *address = std::getenv("TILEFLOW_POOL");
            std::vector<unsigned char> data;
            if (address && image_lab::shared_input::readRegion(address,setting("IMAGE_JOB_KEY"),region,data)) {
                image_lab::event(dir,tile,attempt,"source-shared",getpid());
                return data;
            }
            if (address) image_lab::event(dir,tile,attempt,"source-inode",getpid());
            return image_lab::source(dir,region);
        };
        image_lab::output::Buffer result(t.bytes());
        if (t.operation == "gaussian" || t.operation == "sobel" || t.operation == "median") {
            const bool sobel = t.operation == "sobel";
            const bool median = t.operation == "median";
            unsigned r = t.operation == "gaussian" ? 2 : 1;
            auto region = t;
            region.x -= std::min(r,t.x);
            region.y -= std::min(r,t.y);
            region.w = std::min(t.width,t.x+t.w+r)-region.x;
            region.h = std::min(t.height,t.y+t.h+r)-region.y;
            auto input = loadRegion(region);
            mark("input-ready");
            int dx = t.x-region.x, dy = t.y-region.y;
            const char *configured = std::getenv("IMAGE_LAB_BACKEND");
            std::string backend = configured ? configured : "cpu";
            if (access((setting("IMAGE_LAB_ROOT")+"/cpu-fallback").c_str(), F_OK)==0) backend="cpu";
            bool computed = false;
#ifdef IMAGE_LAB_CUDA
            const bool automatic = backend == "auto" && t.operation == "gaussian" &&
                                   t.w >= 1024 && t.h >= 1024 && t.width >= 2048 && t.height >= 2048;
            if (!median && (backend == "cuda" || automatic)) {
                try {
                    cudaTile(input.data(),result.data(),region.w,region.h,dx,dy,t.w,t.h,sobel);
                    computed = true;
                } catch (const std::exception &) {
                    if (!automatic) throw;
                    image_lab::event(dir,tile,attempt,"cuda-fallback",getpid());
                }
                if (computed) image_lab::event(dir,tile,attempt,"cuda-computed",getpid());
            }
#else
            if (!median && backend == "cuda") throw std::runtime_error("worker built without CUDA support");
#endif
            if (!computed && (median || backend == "cpu" || backend == "auto")) {
                for (unsigned y = 0; y < t.h; ++y) {
                    for (unsigned x = 0; x < t.w; ++x) {
                        auto *out = result.data() + 3 * (y * t.w + x);
                        if (median)
                            medianPixel(input.data(), out, region.w, region.h, x + dx, y + dy);
                        else
                            image_lab::neighborhoodPixel(input.data(), out, region.w, region.h, x + dx, y + dy, sobel);
                    }
                }
            } else if (!computed) {
                throw std::runtime_error("unknown image backend: " + backend);
            }
        } else {
            result.take(loadRegion(t));
            mark("input-ready");
            for (unsigned row=0; row<t.h; ++row) {
                auto dst = result.data() + size_t(row)*t.w*3;
                for (unsigned x=0; x<t.w; ++x, dst+=3) {
                    if (t.operation == "invert") {
                        for (int c=0; c<3; ++c) dst[c] = 255-dst[c];
                    } else {
                        unsigned gray = (77u*dst[0]+150u*dst[1]+29u*dst[2]+128u)/256u;
                        dst[0]=dst[1]=dst[2]=static_cast<unsigned char>(gray);
                    }
                }
            }
        }
        mark("computed");
        // Private integration-test gate: the victim has computed every pixel
        // but has not written any staged or committed output for this attempt.
        const char *gateTile = std::getenv("IMAGE_LAB_TEST_GATE_TILE");
        if (gateTile && attempt == 1 && std::to_string(tile) == gateTile) {
            const char *marker = std::getenv("IMAGE_LAB_TEST_GATE_MARKER");
            if (marker && access(marker, F_OK) == 0) {
                image_lab::event(dir,tile,attempt,"test-before-stage",getpid());
                const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(30);
                while (access(marker, F_OK) == 0) {
                    if (std::chrono::steady_clock::now() >= limit)
                        throw std::runtime_error("fault ablation gate timed out");
                    std::this_thread::sleep_for(std::chrono::milliseconds(2));
                }
            }
        }
        if(image_lab::output::enabled()) result.publish(setting("IMAGE_JOB_KEY"),tile,attempt);
        else image_lab::stage(dir,tile,attempt,result.bytes());
        mark("staged");
        return 0;
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}

// Serialize the identity transition with the administrator's pidfd check.
static bool identity(int fd, const std::string &value) {
    if (flock(fd, LOCK_EX)) return false;
    bool ok = !ftruncate(fd,0) && pwrite(fd,value.data(),value.size(),0)==ssize_t(value.size());
    return !flock(fd,LOCK_UN) && ok;
}

int main(int argc, char **argv) {
    if (const char *limit=std::getenv("TILEFLOW_WORKER_AS_MIB")) {
        rlimit bounds{};
        if(getrlimit(RLIMIT_AS,&bounds)) return 2;
        rlim_t bytes=std::strtoull(limit,nullptr,10)*1024*1024;
        if(bytes && bytes<bounds.rlim_cur) {
            bounds.rlim_cur=bytes;
            if(setrlimit(RLIMIT_AS,&bounds)) return 2;
        }
    }
    if (argc==1) return calculate();
    if (argc!=2 || std::string(argv[1])!="--resident" || !std::getenv("TILEFLOW_RESIDENT")) return 2;
    const auto parent=getppid();
    if (prctl(PR_SET_PDEATHSIG,SIGTERM) || parent!=getppid() || parent==1) return 2;
    auto path=setting("IMAGE_LAB_ROOT")+"/resident-"+std::to_string(getpid());
    int fd=open(path.c_str(),O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    if (fd<0 || !identity(fd,"")) return 2;
    char buf[128];
    while (true) {
        auto n=recv(STDIN_FILENO,buf,sizeof(buf),0);
        if (n<=0 || n==sizeof(buf)) break;
        std::istringstream in(std::string(buf,n));
        std::string key;
        int tile,attempt,delay;
        std::string backend;
        if (!(in>>key>>tile>>attempt>>delay>>backend) || (backend!="cpu" && backend!="cuda" && backend!="auto") || tile<0 || attempt<1 || key.size()!=32) return 2;
        setenv("IMAGE_JOB_KEY",key.c_str(),1);
        setenv("AF_TASK_ID",std::to_string(tile).c_str(),1);
        setenv("IMAGE_ATTEMPT",std::to_string(attempt).c_str(),1);
        setenv("IMAGE_DEMO_DELAY_MS",std::to_string(delay).c_str(),1);
        setenv("IMAGE_LAB_BACKEND",backend.c_str(),1);
        if (!identity(fd,key+" "+std::to_string(tile)+" "+std::to_string(attempt))) return 2;
        unsigned char result=calculate();
        if (!identity(fd,"") || send(STDIN_FILENO,&result,1,MSG_NOSIGNAL)!=1 || result) break;
    }
    close(fd);
    unlink(path.c_str());
    return 0;
}
