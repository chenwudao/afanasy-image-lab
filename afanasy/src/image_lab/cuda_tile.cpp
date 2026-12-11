#include <cuda.h>
#include <filesystem>
#include <stdexcept>
#include <string>

static void checked(CUresult result) {
    if (result == CUDA_SUCCESS) return;
    const char *message = nullptr;
    cuGetErrorString(result, &message);
    throw std::runtime_error(std::string("CUDA: ") + (message ? message : "unknown error"));
}

// Each worker is a single-use process. Context destruction releases all device resources.
void cudaTile(const unsigned char *input, unsigned char *output, int stride, int rows,
              int dx, int dy, int w, int h, int sobel) {
    checked(cuInit(0));
    CUdevice dev;
    checked(cuDeviceGet(&dev, 0));
    CUcontext ctx;
    checked(cuCtxCreate_v2(&ctx, 0, dev));
    try {
        auto path = std::filesystem::canonical("/proc/self/exe").parent_path() / "image-filter.ptx";
        CUmodule module;
        CUfunction kernel;
        checked(cuModuleLoad(&module, path.c_str()));
        checked(cuModuleGetFunction(&kernel, module, "filterTile"));
        CUdeviceptr src, dst;
        const size_t inBytes = size_t(stride)*rows*3, outBytes = size_t(w)*h*3;
        checked(cuMemAlloc(&src, inBytes));
        checked(cuMemAlloc(&dst, outBytes));
        checked(cuMemcpyHtoD(src, input, inBytes));
        void *args[] = {&src,&dst,&stride,&rows,&dx,&dy,&w,&h,&sobel};
        checked(cuLaunchKernel(kernel,(w+15)/16,(h+15)/16,1,16,16,1,0,nullptr,args,nullptr));
        checked(cuMemcpyDtoH(output, dst, outBytes));
    } catch (...) {
        cuCtxDestroy(ctx);
        throw;
    }
    checked(cuCtxDestroy(ctx));
}
