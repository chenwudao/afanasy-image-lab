#pragma once
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <mutex>

namespace image_wake {
// One consumer. Keep a pending bit for messages arriving during a solve.
struct Signal {
    std::mutex mutex;
    std::condition_variable condition;
    bool pending = false;
};
inline Signal &signal() { static Signal instance; return instance; }
inline bool enabled() { static const bool active = std::getenv("TILEFLOW_WAKE") != nullptr; return active; }
inline void notify() {
    if (!enabled()) return;
    Signal &s = signal();
    std::lock_guard<std::mutex> guard(s.mutex);
    s.pending = true;
    s.condition.notify_one();
}
inline void wait() {
    Signal &s = signal();
    std::unique_lock<std::mutex> guard(s.mutex);
    s.condition.wait_for(guard, std::chrono::seconds(1), [&s]{return s.pending;});
    s.pending = false;
}
}
