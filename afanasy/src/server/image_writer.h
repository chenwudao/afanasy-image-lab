#pragma once
#include "image_wake.h"
#include "../image_lab/shared_output.h"
#include "../image_lab/tile_store.h"
#include <condition_variable>
#include <deque>
#include <future>
#include <thread>

namespace image_lab {
// Only immutable, sealed buffers cross this boundary. TaskRun and scheduler
// objects stay on the run thread. Failure is delivered to every affected task.
class ImageWriter {
    struct Entry {
        std::string key;
        PendingTile tile;
        std::promise<void> ack;
    };
    std::mutex mutex;
    std::condition_variable changed;
    std::deque<Entry> queue;
    size_t buffered=0;
    bool stopping=false;
    std::thread writer;
    void run() {
        for (;;) {
            std::vector<Entry> batch;
            {
                std::unique_lock<std::mutex> lock(mutex);
                changed.wait(lock,[&]{ return stopping || !queue.empty(); });
                if (queue.empty()) return;
                if (!stopping && queue.size()==1)
                    changed.wait_for(lock,std::chrono::milliseconds(2),[&]{return stopping || queue.size()>=8;});
                while (!queue.empty() && batch.size()<16 &&
                       (batch.empty() || batch.front().key==queue.front().key)) {
                    batch.push_back(std::move(queue.front()));
                    queue.pop_front();
                }
            }
            std::exception_ptr error;
            try {
                std::vector<PendingTile> items;
                for (const auto &e:batch) items.push_back(e.tile);
                commitGroup(jobDirectory(batch.front().key),items);
            } catch (...) { error=std::current_exception(); }
            size_t bytes=0;
            for (auto &e:batch) {
                bytes+=e.tile.pixels->size;
                if (!error) {
                    if (batch.size()>1) observe(e.key,e.tile.tile,e.tile.attempt,"batch-saved",batch.size());
                    observe(e.key,e.tile.tile,e.tile.attempt,"committed");
                    e.ack.set_value();
                } else e.ack.set_exception(error);
            }
            batch.clear();
            {
                std::lock_guard<std::mutex> lock(mutex);
                buffered-=bytes;
            }
            changed.notify_all();
            image_wake::notify();
        }
    }
    ImageWriter():writer([this]{run();}) {}
public:
    static ImageWriter &instance() {
        // Ensure the scheduler's wake signal also outlives the writer at shutdown.
        image_wake::signal();
        static ImageWriter current;
        return current;
    }
    std::future<void> submit(const std::string &key, PendingTile tile) {
        std::unique_lock<std::mutex> lock(mutex);
        changed.wait(lock,[&]{return queue.size()<64 && buffered+tile.pixels->size<=64ull*1024*1024;});
        buffered+=tile.pixels->size;
        queue.push_back({key,std::move(tile),std::promise<void>()});
        auto result=queue.back().ack.get_future();
        changed.notify_one();
        return result;
    }
    ~ImageWriter() {
        { std::lock_guard<std::mutex> lock(mutex); stopping=true; }
        changed.notify_all();
        writer.join();
    }
};
}
