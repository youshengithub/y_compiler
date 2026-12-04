#include <file_checksum.y>
#include <system.y>

int path[1024];int length;
length=read_arg(0,path,1024);
if(args_count()!=1 || length<=0){exit_process(2);}

int digest;digest=crc32_file(path,length,-1);
if(digest<0){exit_process(1);}
outnum(digest);out(10);
