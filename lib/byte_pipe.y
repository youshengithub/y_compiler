#ifndef __BYTE_PIPE_Y__
#define __BYTE_PIPE_Y__

#include <thread.y>

#define BYTE_MESSAGE_WAIT -2
#define BYTE_MESSAGE_SHORT -3
#define BYTE_MESSAGE_CAPACITY 255

class BytePipe{
    IntChannel messages;

    int init(){
        if(messages.id()>0){return -1;}
        return messages.init(256);
    }

    // The caller's buffer may be reused as soon as this returns.
    int send(int data[255], int size){
        if(size<0 || size>BYTE_MESSAGE_CAPACITY){return -1;}
        int record[256];record[0]=size;
        int i;
        for(i=0;i<size;i++){
            if(data[i]<0 || data[i]>255){return -1;}
            record[i+1]=data[i];
        }
        return channel_send_record(messages.id(),record,size+1);
    }

    // A short destination preserves the entire next message for retry.
    int try_receive(int output[255], int capacity, int length[1]){
        return channel_receive_record(messages.id(),output,capacity,length);
    }

    // The timed form returns BYTE_MESSAGE_WAIT when the open queue stays empty.
    int receive_for(int output[255],int capacity,int length[1],int milliseconds){
        if(milliseconds<0){return -1;}
        return channel_receive_record_for(messages.id(),output,capacity,length,milliseconds);
    }

    int receive(int output[255],int capacity,int length[1]){
        return channel_receive_record_for(messages.id(),output,capacity,length,-1);
    }

    int seal(){
        return messages.seal();
    }

    int close(){
        return messages.close();
    }
};

#endif
