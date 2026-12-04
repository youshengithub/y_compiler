#ifndef __FILE_CHECKSUM_Y__
#define __FILE_CHECKSUM_Y__

#include <checksum.y>
#include <file.y>

// Read from an open file's current position. A limit of -1 means through EOF.
int crc32_read(int handle,int limit){
    if(limit< -1){return -1;}
    Crc32 checksum;checksum.init();
    int data[1024];int count;int remaining;int request;
    remaining=limit;
    count=1;
    while(count>0){
        request=1024;
        if(limit>=0 && remaining<1024){request=remaining+1;}
        count=file_read(handle,data,request);
        if(count>0){
            if((limit>=0 && count>remaining) || checksum.update(data,count)!=count){count=-1;}
            else if(limit>=0){remaining-=count;}
        }
    }
    if(count<0){return -1;}
    return checksum.digest();
}

// Return the unsigned CRC32, or -1 on error or when the byte limit is exceeded.
int crc32_file(int path[1024],int length,int limit){
    if(limit< -1){return -1;}
    File input;input.init();
    if(input.open(path,length,FILE_READ)!=0){return -1;}
    int digest;digest=crc32_read(input.handle,limit);
    if(input.close()!=0){return -1;}
    return digest;
}

#endif
