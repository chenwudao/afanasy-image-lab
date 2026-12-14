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

    std::string record(const Candidate &c) const {
        std::ostringstream out;
        out << mode << ',' << rule << ',' << (c.high ? "high" : "normal") << ','
            << c.tiles << ',' << (rule=="sjf" && c.high ? 3 : 1) << ','
            << c.waitMs << ',' << threshold << ',' << streak << ',' << both << ',' << c.sequence;
        return out.str();
    }
};

// Called on the solver thread. Probing a job must never consume a turn.
class Scheduler {
    std::string previousMode, lastOwner, lastNormalOwner, lastUrgentOwner;
    unsigned streak = 0;

public:
    Decision choose(const std::vector<Candidate> &ready, const std::string &mode, int64_t threshold) const {
        bool normal=false, high=false, overdue=false, severalOwners=false;
        for (const auto &c : ready) {
            high |= c.high;
            normal |= !c.high;
            overdue |= !c.high && c.waitMs >= threshold;
            severalOwners |= c.owner != ready.front().owner;
        }
        const bool both = high && normal;
        const unsigned used = mode==previousMode ? streak : 0;
        std::string rule = mode;
        if (mode=="adaptive") {
            // Aging alone can place a whole, older batch ahead of the next
            // ordinary request. Reserve grants while both classes are eligible.
            if (both) rule=overdue ? "interleave" : "weighted";
            else if (severalOwners) rule="fair";
            else if (overdue) rule="aging";
            else rule="sjf";
        }
        auto rank = [&](const Candidate &c) -> int64_t {
            if (rule=="fifo") return 0;
            if (rule=="sjf") return c.tiles * (c.high ? 1 : 3);
            if (rule=="aging" && !c.high && c.waitMs>=threshold) return 0;
            if (rule=="weighted" && both && used>=3) return c.high ? 1 : 0;
            if (rule=="interleave" && used>=1) return c.high ? 1 : 0;
            return c.high ? 0 : 1;
        };
        auto ownerRank = [&](const Candidate &c) {
            return std::make_pair(mode==previousMode && c.owner<=lastOwner, c.owner);
        };
        auto better = [&](const Candidate &a, const Candidate &b) {
            if (rule=="fair" && a.owner!=b.owner) return ownerRank(a)<ownerRank(b);
            if (rank(a)!=rank(b)) return rank(a)<rank(b);
            const auto &cursor = a.high ? lastUrgentOwner : lastNormalOwner;
            if (mode=="adaptive" && both && a.owner!=b.owner && previousMode==mode && !cursor.empty()) {
                return std::make_pair(a.owner<=cursor,a.owner) < std::make_pair(b.owner<=cursor,b.owner);
            }
            return a.sequence<b.sequence;
        };
        auto winner = std::min_element(ready.begin(),ready.end(),better);
        return {size_t(winner-ready.begin()),mode,rule,both,used,threshold};
    }

    void dispatched(const Decision &decision, const Candidate &c) {
        if (decision.mode!=previousMode) {
            lastNormalOwner.clear();
            lastUrgentOwner.clear();
        }
        (c.high ? lastUrgentOwner : lastNormalOwner)=c.owner;
        previousMode=decision.mode;
        lastOwner=c.owner;
        streak=(decision.rule=="weighted" || decision.rule=="interleave") &&
               decision.both && c.high ? decision.streak+1 : 0;
    }
};
}
