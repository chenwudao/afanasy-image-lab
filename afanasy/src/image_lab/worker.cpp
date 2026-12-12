#include "tile_store.h"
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

int main() {
    try {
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
        std::vector<unsigned char> result;
        if (t.operation == "gaussian" || t.operation == "sobel" || t.operation == "median") {
            const bool sobel = t.operation == "sobel";
            const bool median = t.operation == "median";
            unsigned r = t.operation == "gaussian" ? 2 : 1;
            auto region = t;
            region.x -= std::min(r,t.x);
            region.y -= std::min(r,t.y);
            region.w = std::min(t.width,t.x+t.w+r)-region.x;
            region.h = std::min(t.height,t.y+t.h+r)-region.y;
            auto input = image_lab::source(dir,region);
            result.resize(t.bytes());
            int dx = t.x-region.x, dy = t.y-region.y;
            const char *setting = std::getenv("IMAGE_LAB_BACKEND");
            std::string backend = setting ? setting : "cpu";
            if (median || backend == "cpu") {
                for (unsigned y = 0; y < t.h; ++y) {
                    for (unsigned x = 0; x < t.w; ++x) {
                        auto *out = result.data() + 3 * (y * t.w + x);
                        if (median)
                            medianPixel(input.data(), out, region.w, region.h, x + dx, y + dy);
                        else
                            image_lab::neighborhoodPixel(input.data(), out, region.w, region.h, x + dx, y + dy, sobel);
                    }
                }
            } else if (backend == "cuda") {
#ifdef IMAGE_LAB_CUDA
                cudaTile(input.data(),result.data(),region.w,region.h,dx,dy,t.w,t.h,sobel);
                image_lab::event(dir,tile,attempt,"cuda-computed",getpid());
#else
                throw std::runtime_error("worker built without CUDA support");
#endif
            } else {
                throw std::runtime_error("unknown image backend: " + backend);
            }
        } else {
            result = image_lab::source(dir,t);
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
        image_lab::stage(dir,tile,attempt,result);
        return 0;
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
