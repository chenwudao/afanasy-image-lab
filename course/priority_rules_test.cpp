#include "../afanasy/src/image_lab/dispatch_policy.h"
#include <cassert>
#include <iostream>

using namespace image_schedule;

int main() {
    Scheduler scheduler;
    std::vector<Candidate> jobs = {{1,10,2,false,"a"}, {2,5,4,true,"a"}, {3,4,1,false,"b"}};
    auto pick = [&](const std::string &mode) { return scheduler.choose(jobs,mode,100); };
    assert(pick("fifo").index==0);
    assert(pick("priority").index==1);
    assert(pick("sjf").index==2); // 1 is less than 4/3.
    jobs[2].tiles=2;
    assert(pick("sjf").index==1);
    assert(pick("fair").index==1);
    scheduler.dispatched(pick("fair"),jobs[1]);
    assert(pick("fair").index==2);
    assert(pick("aging").index==1);
    jobs[0].waitMs=100;
    assert(pick("aging").index==0);
    assert(pick("adaptive").index==1 && pick("adaptive").rule=="interleave");
    jobs[0].waitMs=99;
    for (int n=0; n<3; ++n) {
        auto selected=pick("adaptive");
        assert(selected.rule=="weighted" && selected.index==1);
        assert(pick("adaptive").streak==unsigned(n)); // repeated probes cannot consume quota
        scheduler.dispatched(selected,jobs[1]);
    }
    assert(pick("adaptive").index==0);
    jobs[0].waitMs=100;
    for(int i=0;i<40;++i) {
        const auto turn=pick("adaptive");
        assert(turn.rule=="interleave");
        assert(turn.index==unsigned(i%2 ? 1 : (i%4==0 ? 0 : 2)));
        assert(pick("adaptive").index==turn.index);
        scheduler.dispatched(turn,jobs[turn.index]);
    }
    jobs[0].waitMs=99;
    jobs[1].high=false;
    assert(pick("adaptive").rule=="fair");
    jobs.pop_back();
    assert(pick("adaptive").rule=="sjf");
    jobs={{1,110,1,true,"a"}, {2,110,1,true,"b"}, {3,111,1,false,"c"}};
    Scheduler concurrent;
    for(int i=0;i<80;++i) {
        auto grant=concurrent.choose(jobs,"adaptive",100);
        assert(grant.index==unsigned(i%2 ? 2 : (i/2)%2));
        concurrent.dispatched(grant,jobs[grant.index]);
    }
    std::cout << "PASS priority weights, fair rotation, aging threshold, adaptive choices and probe stability\n";
}
