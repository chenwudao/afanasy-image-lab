#include "neighborhood.h"

extern "C" __global__ void filterTile(const unsigned char *input, unsigned char *output,
                                      int stride, int rows, int dx, int dy, int w, int h, int sobel) {
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x < w && y < h)
        image_lab::neighborhoodPixel(input, output+3*(y*w+x), stride, rows, x+dx, y+dy, sobel);
}
