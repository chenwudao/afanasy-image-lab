#include "../afanasy/src/image_lab/tile_store.h"
#include "../afanasy/src/image_lab/inode_fs.h"
#include "../afanasy/src/image_lab/shared_output.h"
#include <algorithm>
#include <cerrno>
#include <iostream>
#include <system_error>

using namespace image_lab;
void expect(bool flag) { if(!flag) throw std::runtime_error("output invariant"); }
int main(int argc,char **argv) {
    if (argc!=2) return 2;
    std::string token="check"+std::to_string(getpid());
    setenv("IMAGE_LAB_ROOT",argv[1],1);
    setenv("TILEFLOW_OUTPUT",token.c_str(),1);
    std::string key(32,'7'), dir="/"+key;
    std::string spec="7 5 5 invert normal 2 1";
    {
        Disk disk(true,true,64);
        disk.mkdir(dir);
        disk.put(dir+"/manifest",Bytes(spec.begin(),spec.end()));
        disk.save();
    }
    auto make=[&](int tile,int attempt,size_t size) {
        output::Inbox inbox;
        inbox.openFor(key,tile,attempt);
        output::Buffer bytes(size);
        std::fill_n(bytes.data(),size,tile+1);
        bytes.publish(key,tile,attempt);
        auto mapped=inbox.take();
        unsigned char marker=255;
        expect(pwrite(mapped->fd.n,&marker,1,0)==-1 && errno==EPERM);
        return PendingTile{tile,attempt,mapped};
    };
    auto a=make(0,reserveAttempt(dir,0,0),45);
    auto b=make(1,reserveAttempt(dir,1,0),60);
    auto reject=[&](std::vector<PendingTile> batch) {
        bool failed=false;
        try {commitGroup(dir,batch);}
        catch (const std::runtime_error &) {failed=true;}
        expect(failed && !Disk().exists(dir+"/tile-0.rgb") && !Disk().exists(dir+"/result.png"));
    };
    reject({a,a});
    reject({a,make(1,1,59)});
    int newer=reserveAttempt(dir,1,1);
    reject({a,b});
    auto valid=make(1,newer,60);
    {
        Disk disk(true);
        disk.put("/filler",Bytes((disk.freeBlocks()-2)*4092,17));
        disk.save();
    }
    bool full=false;
    try {commitGroup(dir,{a,valid});}
    catch (const std::system_error &e) {full=e.code().value()==ENOSPC;}
    expect(full);
    expect(!Disk().exists(dir+"/tile-0.rgb") && !Disk().exists(dir+"/tile-1.rgb") && !Disk().exists(dir+"/result.png"));
    {Disk disk(true);disk.erase("/filler");disk.save();}
    commitGroup(dir,{a,valid});
    expect(Disk().read(dir+"/tile-0.rgb")==Bytes(45,1));
    expect(Disk().read(dir+"/tile-1.rgb")==Bytes(60,2));
    expect(Disk().exists(dir+"/result.png"));
    Disk().verify();
    std::cout<<"PASS sealed transfer, duplicate, partial, stale, full disk rollback, retry and atomic PNG\n";
}
