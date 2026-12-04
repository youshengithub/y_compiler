#ifndef __RECORD_BUFFER_Y__
#define __RECORD_BUFFER_Y__

#include <binary.y>
#include <checksum.y>
#include <memory.y>

#define BINARY_RECORD_BUFFER_SIZE 1024
#define BINARY_RECORD_BAD -1
#define BINARY_RECORD_SHORT -2

class BinaryRecord{
    BinaryBuffer data;
    Crc32 crc;

    void init(){
        data.init();
        crc.init();
    }

    int assign(int input[1024], int size){
        return data.assign(input,size);
    }

    int size(){
        return data.size();
    }

    // The record is u16 length, bytes, then CRC32 of those bytes (big endian).
    int append(int bytes[1018], int length){
        if(length<0 || length>1018){return BINARY_RECORD_BAD;}
        if(length+6>BINARY_RECORD_BUFFER_SIZE-data.size()){return BINARY_RECORD_SHORT;}
        crc.reset();
        if(crc.update(bytes,length)!=length){return BINARY_RECORD_BAD;}
        int checksum;checksum=crc.digest();
        int start;start=data.size();
        int source;source=&bytes[0];
        int target;target=&data.storage[start];
        if(length>0 && source<target+length+6 && target<source+length){return BINARY_RECORD_BAD;}
        data.write_int(length,2,BYTE_ORDER_BIG);
        if(data.append(bytes,length)!=length){data.used=start;return BINARY_RECORD_BAD;}
        data.write_int(checksum,4,BYTE_ORDER_BIG);
        return length;
    }

    // Preserve the cursor and destination on first failure and short output.
    int next(int bytes[1018], int capacity, int size[1]){
        if(capacity<0 || capacity>100000){return BINARY_RECORD_BAD;}
        if(data.remaining()==0){return 0;}
        int destination;int status;
        destination=&bytes[0];status=&size[0];
        if(destination<0 || destination>100000-capacity || status<0 || status>=100000 ||
           (status>=destination && status<destination+capacity)){return BINARY_RECORD_BAD;}
        int start;start=data.position;
        int scalar[1];
        if(data.read_int(2,BYTE_ORDER_BIG,scalar)!=1){return BINARY_RECORD_BAD;}
        int length;length=scalar[0];
        if(length>data.remaining()-4){data.seek(start);return BINARY_RECORD_BAD;}
        int first;first=data.position;
        data.seek(first+length);
        data.read_int(4,BYTE_ORDER_BIG,scalar);
        crc.reset();
        if(crc.update(&data.storage[first],length)!=length || crc.digest()!=scalar[0]){
            data.seek(start);return BINARY_RECORD_BAD;
        }
        if(capacity<length){data.seek(start);return BINARY_RECORD_SHORT;}
        if(array_move(bytes,&data.storage[first],length)!=length){
            data.seek(start);
            return BINARY_RECORD_BAD;
        }
        size[0]=length;
        return 1;
    }

    int rewind(){
        return data.seek(0);
    }

    int copy_to(int bytes[1024], int capacity){
        return data.copy_to(bytes,capacity);
    }
};

#endif
