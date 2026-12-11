#pragma once

#ifdef __CUDACC__
#define IMAGE_PIXEL __device__ inline
#else
#define IMAGE_PIXEL inline
#endif

namespace image_lab {
IMAGE_PIXEL int bounded(int n, int limit) {
    return n < 0 ? 0 : (n >= limit ? limit - 1 : n);
}

// The rectangle already contains the halo. Clamping only affects actual image edges.
IMAGE_PIXEL void neighborhoodPixel(const unsigned char *input, unsigned char *out,
                                   int stride, int rows, int x, int y, bool sobel) {
    if (sobel) {
        int gx = 0, gy = 0;
        for (int j = -1; j <= 1; ++j) {
            for (int i = -1; i <= 1; ++i) {
                const auto *p = input + 3 * (bounded(y+j,rows)*stride + bounded(x+i,stride));
                const int gray = (77*p[0]+150*p[1]+29*p[2]+128)/256;
                gx += gray*i*(j == 0 ? 2 : 1);
                gy += gray*j*(i == 0 ? 2 : 1);
            }
        }
        const int magnitude = (gx < 0 ? -gx : gx) + (gy < 0 ? -gy : gy);
        out[0] = out[1] = out[2] = magnitude > 255 ? 255 : magnitude;
    } else {
        const int k[] = {1,4,6,4,1};
        int sum[3] = {};
        for (int j = -2; j <= 2; ++j) {
            for (int i = -2; i <= 2; ++i) {
                const auto *p = input + 3 * (bounded(y+j,rows)*stride + bounded(x+i,stride));
                for (int c = 0; c < 3; ++c) sum[c] += k[j+2]*k[i+2]*p[c];
            }
        }
        for (int c = 0; c < 3; ++c) out[c] = (sum[c]+128)/256;
    }
}
}
#undef IMAGE_PIXEL
