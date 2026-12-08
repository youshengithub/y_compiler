#ifndef __BYTE_BUFFER_Y__
#define __BYTE_BUFFER_Y__

#define BYTE_BUFFER_MAX_BYTES 268435456
#define BYTE_BUFFER_COPY 14
#define BYTE_BUFFER_CLAIM 15

int byte_buffer_call(int operation,int handle,int offset,int address,int count){
    asm("HOST byte_buffer_call\n");
    return EAX;
}

int byte_buffer_file_call(int operation,int handle,int file,int offset,int count){
    asm("HOST byte_buffer_file_call\n");
    return EAX;
}

int byte_buffer_socket_call(int operation,int handle,int socket,int option,int count){
    asm("HOST byte_buffer_socket_call\n");
    return EAX;
}

// Owns packed bytes in the current thread. Release the handle with close.
class ByteBuffer{
    int handle;

    void init(){
        handle=0;
    }

    int open(int capacity){
        if(handle>0){return -1;}
        handle=byte_buffer_call(1,0,0,0,capacity);
        if(handle<=0){handle=0;return -1;}
        return 0;
    }

    int size() const {
        return byte_buffer_call(3,handle,0,0,0);
    }

    int resize(int count){
        return byte_buffer_call(4,handle,0,0,count);
    }

    int read(int offset,int data[2048],int count){
        return byte_buffer_call(5,handle,offset,&data[0],count);
    }

    int write(int offset,int data[2048],int count){
        return byte_buffer_call(6,handle,offset,&data[0],count);
    }

    int append(int data[2048],int count){
        return byte_buffer_call(7,handle,0,&data[0],count);
    }

    int crc32(int offset,int count){
        return byte_buffer_call(8,handle,offset,0,count);
    }

    int update_crc32(int state,int offset,int count){
        return byte_buffer_call(10,handle,offset,state,count);
    }

    int append_buffer(int source,int offset,int count){
        return byte_buffer_call(9,handle,offset,source,count);
    }

    // Append up to count bytes from the file's current position.
    int append_file(int file,int count){
        return byte_buffer_file_call(1,handle,file,0,count);
    }

    int write_file(int file,int offset,int count){
        return byte_buffer_file_call(2,handle,file,offset,count);
    }

    int append_socket(int socket,int count,int milliseconds){
        return byte_buffer_socket_call(1,handle,socket,milliseconds,count);
    }

    int send_socket(int socket,int offset,int count){
        return byte_buffer_socket_call(2,handle,socket,offset,count);
    }

    int close(){
        int status;status=byte_buffer_call(2,handle,0,0,0);
        if(status==0){handle=0;}
        return status;
    }
};

#endif
