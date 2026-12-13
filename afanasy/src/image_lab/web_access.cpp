#include <cerrno>
#include <system_error>
#include "web_access.h"
#include "inode_fs.h"
#include "tile_store.h"
#include "../libafanasy/rapidjson/document.h"
#include "../libafanasy/rapidjson/stringbuffer.h"
#include "../libafanasy/rapidjson/writer.h"

#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/rand.h>
#include <openssl/sha.h>
#include <sqlite3.h>

#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace image_lab {
namespace {
using Json = rapidjson::Document;
using Value = rapidjson::Value;
using Writer = rapidjson::Writer<rapidjson::StringBuffer>;

struct RequestError { int code; };

std::string field(const Value &object, const char *name) {
    if (!object.HasMember(name) || !object[name].IsString()) throw RequestError{40};
    const auto &value = object[name];
    return std::string(value.GetString(), value.GetStringLength());
}

unsigned number(const Value &object, const char *name, unsigned min, unsigned max) {
    if (!object.HasMember(name) || !object[name].IsUint()) throw RequestError{40};
    auto n = object[name].GetUint();
    if (n < min || n > max) throw RequestError{40};
    return n;
}

std::string hex(const unsigned char *bytes, size_t size) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string value;
    value.reserve(2 * size);
    for (size_t i=0; i<size; ++i) {
        value += digits[bytes[i] >> 4];
        value += digits[bytes[i] & 15];
    }
    return value;
}

std::string digestToken(const std::string &raw) {
    unsigned char bytes[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(raw.data()), raw.size(), bytes);
    return hex(bytes, sizeof(bytes));
}

using Db = std::unique_ptr<sqlite3, decltype(&sqlite3_close)>;
Db openDb() {
    const char *path = std::getenv("IMAGE_LAB_AUTH_DB");
    const char *root = std::getenv("IMAGE_LAB_ROOT");
    if (!root) throw std::runtime_error("missing runtime directory");
    std::string location = path ? path : std::string(root) + "/web.sqlite";
    sqlite3 *handle = nullptr;
    int rc = sqlite3_open_v2(location.c_str(), &handle, SQLITE_OPEN_READWRITE, nullptr);
    Db db(handle, sqlite3_close);
    if (rc != SQLITE_OK) throw std::runtime_error("cannot open authentication database");
    sqlite3_busy_timeout(handle, 10000);
    return db;
}

class Query {
    std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)> statement{nullptr,sqlite3_finalize};
public:
    Query(sqlite3 *db, const char *sql, const std::vector<std::string> &args = {}) {
        sqlite3_stmt *stmt = nullptr;
        if (sqlite3_prepare_v2(db, sql, -1, &stmt, nullptr) != SQLITE_OK)
            throw std::runtime_error("cannot prepare authentication query");
        statement.reset(stmt);
        int index = 1;
        for (const auto &arg : args)
            if (sqlite3_bind_text(stmt, index++, arg.data(), int(arg.size()), SQLITE_TRANSIENT) != SQLITE_OK)
                throw std::runtime_error("cannot bind authentication query");
    }
    bool row() {
        int rc = sqlite3_step(statement.get());
        if (rc != SQLITE_ROW && rc != SQLITE_DONE) throw std::runtime_error("authentication database unavailable");
        return rc == SQLITE_ROW;
    }
    std::string text(int col) const {
        auto *s = reinterpret_cast<const char*>(sqlite3_column_text(statement.get(), col));
        return s ? std::string(s, sqlite3_column_bytes(statement.get(),col)) : "";
    }
};

void writeString(Writer &writer, const std::string &s) { writer.String(s.data(),s.size()); }

struct Principal {
    std::string name, role;
    void output(const std::string &newToken = {}) const {
        rapidjson::StringBuffer buf;
        Writer w(buf);
        w.StartObject(); w.Key("name"); writeString(w, name); w.Key("role"); writeString(w, role);
        if (!newToken.empty()) { w.Key("token"); writeString(w,newToken); }
        w.EndObject();
        std::cout << buf.GetString();
    }
};

Principal authenticate(sqlite3 *db, const Value &request) {
    Query q(db, "SELECT users.name,role FROM sessions JOIN users USING(name) "
                "WHERE token=? AND expires>CAST(strftime('%s','now') AS INTEGER)", {digestToken(field(request,"token"))});
    if (!q.row()) throw RequestError{41};
    return {q.text(0), q.text(1)};
}

bool decimal(const std::string &text, unsigned long &n) {
    if (text.empty() || text.size()>9 || text.find_first_not_of("0123456789")!=std::string::npos) return false;
    n=std::stoul(text);
    return n>0;
}

// Werkzeug stores method, salt and lowercase hex derived key separated by '$'.
// Existing course accounts use PBKDF2-HMAC; also recognize Werkzeug's scrypt format.
bool validPassword(const std::string &stored, const std::string &password) {
    std::istringstream parts(stored);
    std::string method, salt, expected, extra;
    if (!std::getline(parts, method, '$') || !std::getline(parts, salt, '$') ||
        !std::getline(parts, expected) || expected.empty() || salt.empty()) return false;
    std::istringstream parameters(method);
    std::string type, first, second, third;
    std::getline(parameters, type, ':'); std::getline(parameters, first, ':'); std::getline(parameters, second, ':');
    unsigned char key[EVP_MAX_MD_SIZE];
    size_t length = 0;
    if (type=="pbkdf2") {
        unsigned long rounds;
        const EVP_MD *hash = EVP_get_digestbyname(first.c_str());
        if (!hash || !decimal(second,rounds) || std::getline(parameters,extra,':')) return false;
        int size = EVP_MD_size(hash);
        if (size<=0 || size>int(sizeof(key))) return false;
        length = size_t(size);
        if (!PKCS5_PBKDF2_HMAC(password.data(), int(password.size()),
                 reinterpret_cast<const unsigned char*>(salt.data()), int(salt.size()), int(rounds),
                 hash, size, key)) return false;
    } else if (type=="scrypt") {
        unsigned long n, r, p;
        if (!std::getline(parameters,third,':') || std::getline(parameters,extra,':') ||
            !decimal(first,n) || !decimal(second,r) || !decimal(third,p)) return false;
        length=64;
        if (!EVP_PBE_scrypt(password.data(),password.size(),reinterpret_cast<const unsigned char*>(salt.data()),
                salt.size(),n,r,p,512ULL*1024*1024,key,length)) return false;
    } else return false;
    auto actual=hex(key,length);
    OPENSSL_cleanse(key,sizeof(key));
    return actual.size()==expected.size() && CRYPTO_memcmp(actual.data(),expected.data(),actual.size())==0;
}

void login(sqlite3 *db, const Value &request) {
    const std::string name=field(request,"name"), password=field(request,"password");
    std::string encoded;
    {
        Query q(db,"SELECT password FROM users WHERE name=?", {name});
        if (!q.row()) throw RequestError{41};
        encoded=q.text(0);
        if (!validPassword(encoded,password)) throw RequestError{41};
    }
    // Do the expensive password derivation before acquiring the write lock.
    // Recheck stored credentials under the lock so a simultaneous reset wins.
    Query(db,"BEGIN IMMEDIATE").row();
    Principal principal;
    {
        Query q(db,"SELECT name,role FROM users WHERE name=? AND password=?", {name,encoded});
        if (!q.row()) throw RequestError{41};
        principal={q.text(0),q.text(1)};
    }
    Query(db,"DELETE FROM sessions WHERE expires<=CAST(strftime('%s','now') AS INTEGER) OR token=?",
          {digestToken(field(request,"token"))}).row();
    unsigned char random[32];
    if (RAND_bytes(random,sizeof(random))!=1) throw std::runtime_error("could not generate session token");
    auto newToken=hex(random,sizeof(random));
    Query(db,"INSERT INTO sessions(token,name,expires) VALUES(?,?,CAST(strftime('%s','now') AS INTEGER)+28800)",
          {digestToken(newToken),principal.name}).row();
    Query(db,"COMMIT").row();
    principal.output(newToken);
}

std::string jobPath(const Value &request) {
    std::string key=field(request,"key");
    if (key.size()!=32 || key.find_first_not_of("0123456789abcdef")!=std::string::npos) throw RequestError{44};
    return "/"+key;
}

void manifest(const Principal &user, const Value &request) {
    auto path=jobPath(request)+"/manifest";
    Disk disk;
    if (!disk.exists(path)) throw RequestError{44};
    auto bytes=disk.read(path);
    if (user.role!="admin") {
        std::string text(bytes.begin(),bytes.end());
        auto start=text.find('\n');
        Json identity;
        if (start==std::string::npos ||
            identity.Parse(text.c_str()+start+1).HasParseError() || !identity.IsObject() ||
            !identity.HasMember("owner") || !identity["owner"].IsString() ||
            field(identity,"owner")!=user.name) throw RequestError{44};
    }
    std::cout.write(reinterpret_cast<const char*>(bytes.data()),bytes.size());
}

uint64_t pixelLimit() {
    const char *setting=std::getenv("OPENCV_IO_MAX_IMAGE_PIXELS");
    if (!setting) return 16ULL*1024*1024;
    // OpenCV size-valued options also accept KB and MB suffixes.
    std::string value(setting);
    size_t end=0;
    uint64_t n=std::stoull(value,&end);
    std::string suffix=value.substr(end);
    uint64_t multiplier=1;
    if (suffix=="KB" || suffix=="kb") multiplier=1024;
    else if (suffix=="MB" || suffix=="mb") multiplier=1024*1024;
    else if (!suffix.empty()) throw std::runtime_error("invalid OpenCV pixel limit");
    if (n>std::numeric_limits<uint64_t>::max()/multiplier) throw std::runtime_error("invalid OpenCV pixel limit");
    return n*multiplier;
}

void admit(const Principal &user, const Value &req, bool replayable) {
    const auto dir=jobPath(req);
    const auto width=number(req,"width",1,65535), height=number(req,"height",1,65535);
    const auto side=number(req,"side",1,4096);
    const bool grid=req.HasMember("cols") || req.HasMember("rows");
    unsigned cols=grid?number(req,"cols",1,width):(width+side-1)/side;
    unsigned rows=grid?number(req,"rows",1,height):(height+side-1)/side;
    if (grid && (uint64_t(cols)*rows>4096 || (width+cols-1)/cols>4096 ||
                 (height+rows-1)/rows>4096)) throw RequestError{40};
    const auto operation=field(req,"operation"), priority=field(req,"priority");
    const auto suffix=field(req,"suffix"), filename=field(req,"filename");
    if (!validOperation(operation) || (priority!="high" && priority!="normal") ||
        (suffix!="png" && suffix!="jpg")) throw RequestError{40};
    // The caller supplies the actual decoded byte length, independently checked against the geometry.
    uint64_t pixels=uint64_t(width)*height;
    if (pixels>pixelLimit()) throw RequestError{45};
    uint64_t size=pixels*3;
    if (!req.HasMember("rgb_size") || !req["rgb_size"].IsUint64() || req["rgb_size"].GetUint64()!=size ||
        !req.HasMember("encoded_size") || !req["encoded_size"].IsUint64()) throw RequestError{40};
    uint64_t encodedSize=req["encoded_size"].GetUint64();
    if (encodedSize>16ULL*1024*1024) throw RequestError{45};
    if (!encodedSize) throw RequestError{40};
    Bytes rgb(size), original(encodedSize);
    if (!std::cin.read(reinterpret_cast<char*>(rgb.data()),rgb.size()) ||
        !std::cin.read(reinterpret_cast<char*>(original.data()),original.size()) ||
        std::cin.peek()!=std::char_traits<char>::eof()) throw RequestError{40};
    static const Bytes pngSignature{0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a};
    static const Bytes jpegSignature{0xff,0xd8,0xff};
    const auto &signature=(suffix=="png") ? pngSignature : jpegSignature;
    if (original.size()<signature.size() || !std::equal(signature.begin(),signature.end(),original.begin()))
        throw RequestError{40};
    rapidjson::StringBuffer out;
    Writer w(out);
    w.StartObject(); w.Key("owner"); writeString(w,user.name); w.Key("filename"); writeString(w,filename); w.EndObject();
    std::ostringstream spec;
    spec << width << ' ' << height << ' ' << side << ' ' << operation << ' ' << priority;
    if (grid) spec << ' ' << cols << ' ' << rows;
    spec << '\n' << out.GetString();
    const std::string description=spec.str();
    Disk disk(true,true);
    const Bytes metadata(description.begin(),description.end());
    if (disk.exists(dir)) {
        if (!replayable || disk.read(dir+"/manifest") != metadata ||
            !disk.exists(dir+"/original."+suffix) || disk.read(dir+"/original."+suffix) != original)
            throw RequestError{46};
    } else {
        disk.mkdir(dir);
        disk.put(dir+"/manifest",metadata);
        disk.put(dir+"/source.rgb",rgb);
        disk.put(dir+"/original."+suffix,original);
        disk.save();
    }
    rapidjson::StringBuffer admitted;
    Writer result(admitted);
    result.StartObject();
    result.Key("tiles"); result.Uint64(uint64_t(cols)*rows);
    result.Key("priority"); result.Int(priority=="high" ? 100 : 50);
    result.Key("owner"); writeString(result,user.name);
    result.EndObject();
    std::cout << admitted.GetString();
}
}

int webRequest(const std::string &operation) {
    try {
        std::string line;
        if (!std::getline(std::cin,line)) throw RequestError{40};
        Json request;
        if (request.Parse(line.c_str()).HasParseError() || !request.IsObject()) throw RequestError{40};
        auto db=openDb();
        if (operation=="login") { login(db.get(),request); return 0; }
        auto user=authenticate(db.get(),request);
        if (operation=="session" || operation=="admin") {
            if (operation=="admin" && user.role!="admin") throw RequestError{43};
            user.output();
        } else if (operation=="manifest") manifest(user,request);
        else if (operation=="admit" || operation=="admit-replayable")
            admit(user,request,operation=="admit-replayable");
        else if (operation=="logout")
            Query(db.get(),"DELETE FROM sessions WHERE token=?", {digestToken(field(request,"token"))}).row();
        else throw RequestError{40};
        return 0;
    } catch (const RequestError &e) { return e.code; }
    catch (const std::system_error &e) {
        if (e.code().value()==ENOSPC) return 47;
        throw;
    }
}
}
