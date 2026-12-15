#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace image_schedule {
using Clock = std::chrono::steady_clock;
using Time = Clock::time_point;

inline bool valid(const std::string &name) {
    return name=="priority" || name=="fifo" || name=="weighted" || name=="sjf" ||
           name=="fair" || name=="aging" || name=="adaptive";
}

struct Candidate {
    uint64_t sequence;
    int64_t waitMs;
    int64_t tiles;
    bool high;
    std::string owner;
};

struct Decision {
    size_t index;
    std::string mode;
    std::string rule;
    bool both;
    unsigned streak;
    int64_t threshold;

    unsigned slots, urgentRunning, urgentLimit;
    bool limited;

    std::string record(const Candidate &c) const {
        std::ostringstream out;
        out << mode << ',' << rule << ',' << (c.high ? "high" : "normal") << ','
            << c.tiles << ',' << (rule=="weighted" ? 2 : 1) << ','
            << c.waitMs << ',' << threshold << ',' << streak << ',' << both << ',' << c.sequence << ',' << slots << ',' << urgentRunning << ',' << urgentLimit << ',' << limited;
        return out.str();
    }
};

// Called on the solver thread. Probing a job must never consume a turn.
class Scheduler {
    struct Turn { std::string owner; unsigned grants=0; };
    Turn turns[2];
    unsigned streak=0;

public:
    Decision choose(const std::vector<Candidate> &ready, const std::string &mode, int64_t threshold,
                    unsigned slots=4, unsigned urgentRunning=0) const {
        bool normal=false, high=false;
        for (const auto &c: ready) (c.high ? high : normal)=true;
        const bool both=high && normal;
        // Borrow spare capacity. On single-slot machines only completed grants count.
        slots=std::max(1u,slots);
        const unsigned limit=slots==1 ? 1 : slots-(slots+3)/4;
        const bool limited=both && (slots==1 ? streak>=3 : urgentRunning>=limit);
        const bool urgent=high && !limited;
        const auto &turn=turns[urgent];
        std::string rule=mode;
        if (mode=="adaptive") {
            bool old=false, multiple=false;
            std::string first;
            for (const auto &c: ready) if (c.high==urgent) {
                if (first.empty()) first=c.owner;
                multiple |= first!=c.owner;
                old |= c.waitMs>=threshold;
            }
            rule=old ? "aging" : multiple ? "fair" : "sjf";
        }
        auto better=[&](const Candidate &a,const Candidate &b) {
            if (a.high!=b.high) return a.high==urgent;
            if ((rule=="fair" || rule=="weighted") && a.owner!=b.owner) {
                if (rule=="weighted" && turn.grants==1 &&
                    (a.owner==turn.owner || b.owner==turn.owner)) return a.owner==turn.owner;
                return std::make_pair(a.owner<=turn.owner,a.owner) <
                       std::make_pair(b.owner<=turn.owner,b.owner);
            }
            if (rule=="aging") {
                if ((a.waitMs>=threshold)!=(b.waitMs>=threshold)) return a.waitMs>=threshold;
                if (a.waitMs>=threshold) return a.sequence<b.sequence;
            }
            if ((rule=="sjf" || rule=="aging") && a.tiles!=b.tiles) return a.tiles<b.tiles;
            return a.sequence<b.sequence;
        };
        auto winner=std::min_element(ready.begin(),ready.end(),better);
        return {size_t(winner-ready.begin()),mode,rule,both,streak,threshold,
                slots,urgentRunning,normal ? limit : slots,limited};
    }

    void dispatched(const Decision &decision,const Candidate &c) {
        auto &turn=turns[c.high];
        turn.grants=(turn.owner==c.owner && turn.grants==1) ? 2 : 1;
        turn.owner=c.owner;
        streak=decision.both && c.high && decision.slots==1 ? std::min(3u,streak+1) : 0;
    }
};
}
