#include "../afanasy/src/image_lab/dispatch_policy.h"
#include <cassert>
#include <iostream>

using namespace image_schedule;

int main() {
    Scheduler scheduler;
    std::vector<Candidate> jobs = {{1,10,2,false,"a"}, {2,5,4,true,"a"}, {3,4,1,false,"b"}};
    for (auto mode: {"priority","fifo","weighted","sjf","fair","aging","adaptive"}) {
        Scheduler s;
        for (unsigned n: {2u,3u,4u,5u,8u,16u}) {
            const unsigned limit=n-(n+3)/4;
            assert(s.choose(jobs,mode,1,n,limit-1).index==1);
            auto normal=s.choose(jobs,mode,1,n,limit);
            assert(normal.index!=1 && normal.limited && normal.urgentLimit==limit);
            assert(!s.choose({jobs[1]},mode,1,n,limit).limited);
        }
        for (int i=0;i<40;i++) {
            auto d=s.choose(jobs,mode,1,1);
            assert((d.index==1)==(i%4!=3));
            assert(s.choose(jobs,mode,1,1).index==d.index);
            s.dispatched(d,jobs[d.index]);
        }
    }
    jobs[1].high=false;
    assert(scheduler.choose(jobs,"priority",1).index==0);
    assert(scheduler.choose(jobs,"sjf",1).index==2);
    assert(scheduler.choose(jobs,"aging",8).index==0);
    assert(scheduler.choose(jobs,"adaptive",50).rule=="fair");
    std::cout << "PASS quota, strict class order, borrowing and single-worker progress\n";
}
