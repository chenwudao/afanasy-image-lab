#include "tile_store.h"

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
        auto result = image_lab::source(dir,t);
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
