#pragma once
#include <map>
#include <string>
#include <vector>
#include <fcntl.h>
namespace AP {
class Filesystem {
public:
 std::map<std::string,std::vector<uint8_t>> files;
 struct Handle { std::string name; size_t pos=0; };
 std::map<int,Handle> handles;
 int next=3,write_calls=0,read_calls=0,close_calls=0;
 bool mounted=true,fail_sync=false,corrupt_read=false,fail_close=false;
 int fail_write_at=-1;
 int fail_close_at=-1;
 void retry_mount() {}
 int64_t disk_space(const char *) { return mounted?1000000:-1; }
 int open(const char *name,int flags) {
  const bool exists=files.count(name);
  if((flags&O_EXCL) && exists) return -1;
  if(!exists && !(flags&O_CREAT)) return -1;
  files[name]; const int fd=next++; handles[fd]={name,0}; return fd;
 }
 int write(int fd,const void *data,size_t n) {
  if(write_calls++==fail_write_at) return -1;
  auto &h=handles.at(fd); const auto p=static_cast<const uint8_t *>(data);
  auto &v=files[h.name]; v.insert(v.end(),p,p+n); h.pos+=n; return int(n);
 }
 int read(int fd,void *data,size_t n) {
  auto &h=handles.at(fd); auto &v=files[h.name]; n=std::min(n,v.size()-h.pos);
  memcpy(data,v.data()+h.pos,n); if(corrupt_read && n) static_cast<uint8_t *>(data)[0]^=1;
  h.pos+=n; read_calls++; return int(n);
 }
 int fsync(int) { return fail_sync?-1:0; }
 int close(int fd) { handles.erase(fd); return fail_close || close_calls++==fail_close_at?-1:0; }
 int unlink(const char *name) { return files.erase(name)?0:-1; }
};
inline Filesystem filesystem;
inline Filesystem &FS() { return filesystem; }
}
