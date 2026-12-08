#ifndef __CHECKSUM_Y__
#define __CHECKSUM_Y__

#include <byte_buffer.y>

int crc32_update_bytes(int data[2048],int count,int state){
    asm("HOST crc32_update_bytes\n");
    return EAX;
}

class Crc32{
    int table[256];
    int state;

    void init(){
        // A reflected CRC is linear. Combine each new bit with the entries
        // for the higher bits, then advance the polynomial to the next bit.
        int byte;int bit;int remainder;int stride;
        table[0]=0;
        remainder=3988292384;
        for(bit=128;bit>0;bit/=2){
            stride=bit*2;
            for(byte=0;byte<256;byte+=stride){
                table[byte+bit]=table[byte]^remainder;
            }
            if((remainder&1)==1){
                remainder=(remainder/2)^3988292384;
            }else{
                remainder=remainder/2;
            }
        }
        this.reset();
    }

    void reset(){
        state=4294967295;
    }

    // Append at most 2048 bytes. Invalid input leaves the checksum unchanged.
    int update(int data[2048], int count){
        if(count<0 || count>2048){return -1;}
        if(count==0){return 0;}
        int next;next=crc32_update_bytes(data,count,state);
        if(next<0){return -1;}
        state=next;
        return count;
    }

    int update_buffer(int source,int offset,int count){
        int next;next=byte_buffer_call(10,source,offset,state,count);
        if(next<0){return -1;}
        state=next;
        return count;
    }

    int digest(){
        return state^4294967295;
    }
};

#endif
