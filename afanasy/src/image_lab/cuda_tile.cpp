#include <cuda.h>
#include <filesystem>
#include <stdexcept>
#include <string>
#include <cstdlib>
#include <cstdio>
#include <memory>

static void checked(CUresult result) {
    if (result == CUDA_SUCCESS) return;
    const char *message = nullptr;
    cuGetErrorString(result, &message);
    throw std::runtime_error(std::string("CUDA: ") + (message ? message : "unknown error"));
}

namespace {
// Each resident child runs one attempt at a time. A synchronous D2H copy
// finishes before the next borrower can reuse either buffer.
struct Device {
    CUcontext ctx = nullptr;
    CUmodule module = nullptr;
    CUfunction kernel = nullptr;
    CUdeviceptr input = 0, output = 0;
    size_t capacity = 0;
    ~Device(){ if (ctx) cuCtxDestroy(ctx); }

    void init() {
        checked(cuInit(0));
        CUdevice dev;
        checked(cuDeviceGet(&dev,0));
        checked(cuCtxCreate_v2(&ctx,0,dev));
        auto path=std::filesystem::canonical("/proc/self/exe").parent_path()/"image-filter.ptx";
        checked(cuModuleLoad(&module,path.c_str()));
        checked(cuModuleGetFunction(&kernel,module,"filterTile"));
    }
    bool reserve(size_t size) {
        if (size<=capacity) return true;
        if (capacity) {
            checked(cuMemFree(input));
            checked(cuMemFree(output));
        }
        checked(cuMemAlloc(&input,size));
        checked(cuMemAlloc(&output,size));
        capacity=size;
        return false;
    }
};
}

void cudaTile(const unsigned char *input, unsigned char *output, int stride, int rows,
              int dx, int dy, int w, int h, int sobel) {
    static thread_local std::unique_ptr<Device> device;
    const auto *setting=std::getenv("TILEFLOW_GPU_POOL_MIB");
    size_t limit=setting ? std::strtoull(setting,nullptr,10)*1024*1024 : 0;
    const size_t inBytes=size_t(stride)*rows*3, outBytes=size_t(w)*h*3;
    try {
        if (limit && 2*inBytes>limit) throw std::runtime_error("CUDA buffer budget exceeded");
        if (!device) {
            device.reset(new Device);
            device->init();
        }
        bool reused=device->reserve(inBytes);
        auto src=device->input, dst=device->output;
        checked(cuMemcpyHtoD(src,input,inBytes));
        void *args[]={&src,&dst,&stride,&rows,&dx,&dy,&w,&h,&sobel};
        checked(cuLaunchKernel(device->kernel,(w+15)/16,(h+15)/16,1,16,16,1,0,nullptr,args,nullptr));
        checked(cuMemcpyDtoH(output,dst,outBytes));
        if (std::getenv("TILEFLOW_PROFILE"))
            std::fprintf(stderr,"CUDA buffers %s %zu bytes\n",reused?"reused":"allocated",2*device->capacity);
        if (!limit) device.reset();
    } catch (...) {
        device.reset();
        throw;
    }
}
