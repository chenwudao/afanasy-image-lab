#pragma once
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <memory>
#include <stdexcept>
#include <string>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <vector>

namespace image_lab {
namespace output {
// A fresh abstract socket for each dispatch. The kernel drops unclaimed file
// descriptors if the server or attempt disappears. No global writable canvas.
struct Fd {
    int n;
    explicit Fd(int fd=-1): n(fd) {}
    Fd(const Fd &)=delete;
    Fd& operator=(const Fd &)=delete;
    ~Fd(){ if (n>=0) close(n); }
};
inline bool enabled() { return std::getenv("TILEFLOW_OUTPUT")!=nullptr; }
inline sockaddr_un address(const std::string& key,int tile,int attempt) {
    sockaddr_un addr{};
    addr.sun_family=AF_UNIX;
    auto name=std::string(std::getenv("TILEFLOW_OUTPUT"))+"."+key+"."+std::to_string(tile)+"."+std::to_string(attempt);
    if (name.size()>=sizeof(addr.sun_path)) throw std::runtime_error("invalid output identity");
    std::memcpy(addr.sun_path+1,name.data(),name.size());
    return addr;
}
inline bool sameUser(int fd) {
    ucred cred{};
    socklen_t size=sizeof(cred);
    return getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&cred,&size)==0 && cred.uid==geteuid();
}

class Buffer {
    Fd fd;
    unsigned char *ptr=nullptr;
    size_t length;
    std::vector<unsigned char> local;
public:
    explicit Buffer(size_t bytes):length(bytes) {
        if (!enabled()) { local.resize(bytes); return; }
        fd.n=memfd_create("tileflow-output",MFD_ALLOW_SEALING|MFD_CLOEXEC);
        if (fd.n<0 || posix_fallocate(fd.n,0,bytes)) throw std::runtime_error("cannot reserve tile output");
        void *p=mmap(nullptr,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd.n,0);
        if (p==MAP_FAILED) throw std::runtime_error("cannot map tile output");
        ptr=static_cast<unsigned char*>(p);
    }
    ~Buffer(){ if (ptr) munmap(ptr,length); }
    unsigned char *data(){ return ptr?ptr:local.data(); }
    void take(std::vector<unsigned char> source) {
        if (source.size()!=length) throw std::runtime_error("invalid source extent");
        if (ptr) std::memcpy(ptr,source.data(),length); else local.swap(source);
    }
    const std::vector<unsigned char>& bytes() const { return local; }
    void publish(const std::string& key,int tile,int attempt) {
        if (!ptr || munmap(ptr,length)) throw std::runtime_error("unmap output failed");
        ptr=nullptr;
        if (fcntl(fd.n,F_ADD_SEALS,F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL))
            throw std::runtime_error("output seal failed");
        auto addr=address(key,tile,attempt);
        Fd link(socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0));
        if (connect(link.n,reinterpret_cast<sockaddr*>(&addr),sizeof(addr)) || !sameUser(link.n))
            throw std::runtime_error("output attempt expired");
        char tag='T';
        iovec data{&tag,1};
        alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))]{};
        msghdr msg{};
        msg.msg_iov=&data; msg.msg_iovlen=1;
        msg.msg_control=control; msg.msg_controllen=sizeof(control);
        auto *h=CMSG_FIRSTHDR(&msg);
        h->cmsg_level=SOL_SOCKET; h->cmsg_type=SCM_RIGHTS; h->cmsg_len=CMSG_LEN(sizeof(int));
        std::memcpy(CMSG_DATA(h),&fd.n,sizeof(int));
        if (sendmsg(link.n,&msg,MSG_NOSIGNAL)!=1) throw std::runtime_error("output transfer failed");
    }
};

struct Mapping {
    Fd fd;
    size_t size=0;
    const unsigned char *data=nullptr;
    ~Mapping(){ if(data) munmap(const_cast<unsigned char*>(data),size); }
};
class Inbox {
    Fd socketFd;
public:
    void openFor(const std::string &key,int tile,int attempt) {
        auto addr=address(key,tile,attempt);
        socketFd.n=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
        if (socketFd.n<0 || bind(socketFd.n,reinterpret_cast<sockaddr*>(&addr),sizeof(addr)) ||
            listen(socketFd.n,1)) throw std::runtime_error("cannot open output inbox");
    }
    std::shared_ptr<Mapping> take() {
        Fd peer(accept4(socketFd.n,nullptr,nullptr,SOCK_CLOEXEC|SOCK_NONBLOCK));
        if (peer.n<0 || !sameUser(peer.n)) throw std::runtime_error("no output from active attempt");
        char tag=0;
        iovec data{&tag,1};
        alignas(cmsghdr) char control[CMSG_SPACE(sizeof(int))]{};
        msghdr msg{};
        msg.msg_iov=&data; msg.msg_iovlen=1;
        msg.msg_control=control; msg.msg_controllen=sizeof(control);
        auto out=std::make_shared<Mapping>();
        auto received=recvmsg(peer.n,&msg,MSG_CMSG_CLOEXEC);
        auto *h=CMSG_FIRSTHDR(&msg);
        if (received<0 || !h || h->cmsg_level!=SOL_SOCKET || h->cmsg_type!=SCM_RIGHTS)
            throw std::runtime_error("missing output descriptor");
        auto count=(h->cmsg_len-CMSG_LEN(0))/sizeof(int);
        auto *fds=reinterpret_cast<int*>(CMSG_DATA(h));
        for (size_t i=1;i<count;i++) close(fds[i]);
        if(count) out->fd.n=fds[0];
        struct stat st{};
        int seals=fcntl(out->fd.n,F_GET_SEALS);
        const int required=F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK;
        if (received!=1 || tag!='T' || count!=1 || (msg.msg_flags&(MSG_CTRUNC|MSG_TRUNC)) ||
            seals<0 || (seals&required)!=required || fstat(out->fd.n,&st) || st.st_size<=0 ||
            st.st_size>48*1024*1024) throw std::runtime_error("invalid output seals or size");
        out->size=st.st_size;
        void *p=mmap(nullptr,out->size,PROT_READ,MAP_SHARED,out->fd.n,0);
        if(p==MAP_FAILED) throw std::runtime_error("cannot map sealed result");
        out->data=static_cast<const unsigned char*>(p);
        return out;
    }
};
}
}
