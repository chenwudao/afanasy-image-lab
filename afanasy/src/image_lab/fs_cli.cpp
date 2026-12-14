#include "inode_fs.h"
#include "tile_store.h"
#include "web_access.h"
#include <cstdlib>
#include <iostream>
#include <iterator>
#include <unistd.h>
#include <utility>
#include <stdexcept>
#include <zlib.h>

using image_lab::Bytes;
using image_lab::Disk;

static uint32_t blockCount(const std::string &value) {
    if (value.empty() || value.find_first_not_of("0123456789") != std::string::npos)
        throw std::runtime_error("invalid block count");
    auto count = std::stoull(value);
    if (count > UINT32_MAX) throw std::runtime_error("block count overflow");
    return static_cast<uint32_t>(count);
}
int main(int argc, char **argv) {
    try {
        if (argc < 2) throw std::runtime_error("expected init, prepare, read, list, mkdir, put, rm, backup or restore");
        std::string op=argv[1];
        if (op=="allocation" && argc==3) {
            std::cout<<Disk().allocation(argv[2])<<"\n";
            return 0;
        }
        if (op=="inventory" && argc==2) {
            std::cout<<Disk().inventory();
            return std::cout ? 0 : 1;
        }
        if (op=="repack" && argc==4) {
            // Local maintenance only. The launcher owns the store lock and supplies
            // a fresh private destination. Never rewrite the source in place.
            Disk source;
            source.verify();
            const std::string dst=argv[2];
            if (dst.empty() || dst[0]!='/' || access((dst+"/disk.img").c_str(),F_OK)==0 ||
                setenv("IMAGE_LAB_ROOT",dst.c_str(),1)) throw std::runtime_error("expected empty destination");
            std::vector<std::string> dirs{"/"}, files;
            {
                Disk target(true,true,blockCount(argv[3]));
                for (size_t i=0;i<dirs.size();++i) {
                    auto parent=dirs[i];
                    for (const auto &name:source.list(parent)) {
                        auto path=(parent=="/"?"":parent)+"/"+name;
                        if (source.isDirectory(path)) {
                            target.mkdir(path);
                            dirs.push_back(path);
                        } else {
                            target.put(path,source.read(path));
                            files.push_back(path);
                        }
                    }
                }
                target.save();
            }
            Disk check;
            check.verify();
            for(const auto &file:files)
                if(source.read(file)!=check.read(file)) throw std::runtime_error("repack mismatch");
            return 0;
        }
        if (op=="web" && argc==3) return image_lab::webRequest(argv[2]);
        if (op=="backup" && argc==3) { Disk::backup(argv[2]); return 0; }
        if (op=="restore" && argc==4) { Disk::restore(argv[2],argv[3]); return 0; }
        if (op=="import-completed" && argc==3) { image_lab::migrateCompleted(argv[2]); return 0; }
        if (op=="init" && argc==3) { Disk disk(true,true,blockCount(argv[2])); return 0; }
        if (op=="prepare" && argc==6) {
            // One namespace checkpoint for all job inputs, including the uploaded bytes.
            std::string dir=argv[2], manifest=argv[3], suffix=argv[5];
            if (suffix!="png" && suffix!="jpg" && suffix!="-") throw std::runtime_error("invalid input format");
            size_t rgbSize=std::stoull(argv[4]);
            Bytes rgb(rgbSize);
            if (!std::cin.read(reinterpret_cast<char*>(rgb.data()),rgbSize)) throw std::runtime_error("short RGB input");
            Bytes original((std::istreambuf_iterator<char>(std::cin)),{});
            Disk disk(true,true);
            disk.mkdir(dir);
            disk.put(dir+"/manifest",Bytes(manifest.begin(),manifest.end()));
            disk.put(dir+"/source.rgb",rgb);
            if (suffix!="-") disk.put(dir+"/original."+suffix,original);
            disk.save(); return 0;
        }
        if (op=="trace" && argc>=3) {
            Disk disk;
            uLong checksum = 0;
            for (int i=2; i<argc; ++i) {
                const auto bytes = disk.read(argv[i]);
                checksum = crc32(checksum, bytes.data(), bytes.size());
            }
            const auto stats = disk.cacheStats();
            std::cout << "{\"capacity\":" << stats.capacity << ",\"accesses\":" << stats.accesses
                      << ",\"hits\":" << stats.hits << ",\"data_preads\":" << stats.dataPreads
                      << ",\"metadata_preads\":" << stats.metadataPreads << ",\"crc32\":" << checksum << "}\n";
            return 0;
        }
        if (op=="verify" && argc==2) {
            const auto version=Disk().verify();
            std::cout << "format=" << version << " block_crc=" << (version==2 ? "verified" : "unavailable") << '\n';
            return 0;
        }
        if (op=="free" && argc==2) { std::cout << Disk().freeBlocks() << '\n'; return 0; }
        if ((op=="file-create" && argc==7) || (op=="file-remove" && argc==4) ||
            (op=="folder-create" && argc==5) || (op=="folder-remove" && argc==4)) {
            const std::string folder=argv[2], name=argv[3];
            const auto hex="0123456789abcdef";
            const bool directory=op=="folder-create" || op=="folder-remove";
            const bool nested=folder.size()>71;
            auto valid=[&](const std::string &s) {
                return s.size()>=18 && s.size()<=75 && s[16]=='-' &&
                       s.substr(0,16).find_first_not_of(hex)==std::string::npos &&
                       s.find('/')==std::string::npos;
            };
            if (folder.size()<71 || folder.compare(0,7,"/files-") ||
                folder.substr(7,64).find_first_not_of(hex)!=std::string::npos ||
                (nested && (directory || folder[71]!='/' || !valid(folder.substr(72)))) || !valid(name))
                throw std::runtime_error("invalid personal file path");
            const auto path=folder+"/"+name;
            Bytes data;
            if (op=="file-create") {
                const auto length=std::stoul(argv[4]);
                if (length<=32 || length>8*1024*1024+32) return 1;
                data.resize(length);
                if (!std::cin.read(reinterpret_cast<char*>(data.data()),length)) return 1;
            }
            Disk disk(true);
            if (nested && !disk.exists(folder)) return 46;
            if (op=="file-create" || op=="folder-create") {
                if ((!directory && disk.freeBlocks()<std::stoull(argv[5])+(data.size()+4091)/4092) ||
                    disk.freeInodes()<(disk.exists(folder)?1u:2u)+std::stoul(argv[directory?4:6])) return 47;
                if (!disk.exists(folder)) disk.mkdir(folder);
                for (const auto &entry:disk.list(folder))
                    if (entry.size()>16 && entry.substr(17)==name.substr(17)) return 46;
                if (directory) disk.mkdir(path);
                else {
                    disk.put(path,data);
                    if (disk.read(path)!=data) throw std::runtime_error("personal file readback failed");
                }
            } else {
                if (disk.isDirectory(path)!=directory || (directory && !disk.list(path).empty())) return 46;
                disk.erase(path);
                if (!nested && disk.list(folder).empty()) disk.erase(folder);
            }
            disk.save();
            return 0;
        }
        if (argc!=3) throw std::runtime_error("expected one absolute image path");
        std::string path=argv[2];
        if (op=="read" || op=="list") {
            Disk disk;
            if (op=="list") for (auto &name:disk.list(path)) std::cout << name << '\n';
            else {
                Bytes bytes=disk.read(path);
                std::cout.write(reinterpret_cast<const char*>(bytes.data()),bytes.size());
            }
            return std::cout ? 0 : 1;
        }
        Disk disk(true);
        if (op=="mkdir") disk.mkdir(path);
        else if (op=="remove-job") {
            if (path.size()!=33 || path[0]!='/' || path.find_first_not_of("0123456789abcdef",1)!=std::string::npos)
                throw std::runtime_error("expected an image job directory");
            if (!disk.exists(path)) return 0;
            for (const auto &entry : disk.list(path)) disk.erase(path+"/"+entry);
            disk.erase(path);
        }
        else if (op=="rm") disk.erase(path);
        else if (op=="put") disk.put(path,Bytes(std::istreambuf_iterator<char>(std::cin),{}));
        else throw std::runtime_error("unknown disk operation");
        disk.save();
        return 0;
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
