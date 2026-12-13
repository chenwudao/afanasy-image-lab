#pragma once
#include "inode_fs.h"
#include <png.h>
#include <zlib.h>
#include <algorithm>
#include <cstring>
#include <string>

namespace image_lab {
struct PngBuffer {
    unsigned char *bytes;
    size_t size, used;
};
inline void appendPng(png_structp png, png_bytep bytes, png_size_t n) {
    auto *out=static_cast<PngBuffer*>(png_get_io_ptr(png));
    if (n>out->size-out->used) png_error(png,"PNG bound exceeded");
    std::memcpy(out->bytes+out->used,bytes,n);
    out->used+=n;
}
// Sample several rows rather than assuming all images resemble the benchmark noise.
inline bool noisy(const Bytes &rgb) {
    if (rgb.size()<8192) return false;
    unsigned char sample[8192], compressed[8448];
    for (size_t i=0;i<8;++i)
        std::memcpy(sample+1024*i,rgb.data()+(rgb.size()-1024)*i/7,1024);
    uLongf size=sizeof(compressed);
    return compress2(compressed,&size,sample,sizeof(sample),1)==Z_OK && size>sizeof(sample)*0.98;
}
inline bool encodeStored(const png_image &img, const Bytes &rgb, PngBuffer &out) {
    auto png=png_create_write_struct(PNG_LIBPNG_VER_STRING,nullptr,nullptr,nullptr);
    if (!png) return false;
    auto info=png_create_info_struct(png);
    if (!info) {
        png_destroy_write_struct(&png,nullptr);
        return false;
    }
    if (setjmp(png_jmpbuf(png))) {
        png_destroy_write_struct(&png,&info);
        return false;
    }
    png_set_write_fn(png,&out,appendPng,nullptr);
    png_set_IHDR(png,info,img.width,img.height,8,PNG_COLOR_TYPE_RGB,PNG_INTERLACE_NONE,
                 PNG_COMPRESSION_TYPE_DEFAULT,PNG_FILTER_TYPE_DEFAULT);
    png_set_sRGB(png,info,PNG_sRGB_INTENT_PERCEPTUAL);
    png_set_filter(png,PNG_FILTER_TYPE_BASE,PNG_FILTER_NONE);
    png_set_compression_level(png,0);
    png_write_info(png,info);
    for (size_t y=0;y<img.height;++y) png_write_row(png,rgb.data()+y*img.width*3);
    png_write_end(png,info);
    png_destroy_write_struct(&png,&info);
    return true;
}
}
