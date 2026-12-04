#ifndef __BUFFERED_FILE_Y__
#define __BUFFERED_FILE_Y__

#include <file.y>
#include <memory.y>

#define BUFFERED_FILE_ERROR -1
#define BUFFERED_FILE_EOF -2
#define BUFFERED_FILE_FULL -3
#define BUFFERED_FILE_BYTES 1024

class BufferedFileReader{
    int handle;
    int buffer[BUFFERED_FILE_BYTES];
    int next;
    int end;

    void init(){
        handle=0;
        next=0;
        end=0;
    }

    int open(int path[4096], int count){
        if(handle!=0){return BUFFERED_FILE_ERROR;}
        int opened;opened=file_open(path,count,FILE_READ);
        if(opened<=0){return BUFFERED_FILE_ERROR;}
        handle=opened;
        return 0;
    }

    int refill(){
        if(handle==0){return BUFFERED_FILE_ERROR;}
        if(next<end){return 0;}
        int size;size=file_read(handle,buffer,BUFFERED_FILE_BYTES);
        if(size<0){return BUFFERED_FILE_ERROR;}
        if(size==0){return BUFFERED_FILE_EOF;}
        next=0;
        end=size;
        return 0;
    }

    int peek(){
        if(next==end){
            int status;status=this.refill();
            if(status<0){return status;}
        }
        return buffer[next];
    }

    int get(){
        if(next==end){
            int status;status=this.refill();
            if(status<0){return status;}
        }
        next++;
        return buffer[next-1];
    }

    // Return the bytes copied. A short count can indicate EOF or a later read error.
    // An error before any bytes were copied returns BUFFERED_FILE_ERROR.
    int read(int output[1024], int count){
        if(handle==0 || count<0 || count>100000){return BUFFERED_FILE_ERROR;}
        if(count==0){return 0;}
        int base;base=&output[0];
        if(base<0 || base>100000-count){return BUFFERED_FILE_ERROR;}
        int copied;copied=end-next;
        if(copied>count){copied=count;}
        if(copied>0){
            if(array_move(output,&buffer[next],copied)!=copied){return BUFFERED_FILE_ERROR;}
            next+=copied;
        }
        int byte;
        if(copied==count){return copied;}
        byte=file_read(handle,&output[copied],count-copied);
        if(byte<0){
            if(copied==0){return BUFFERED_FILE_ERROR;}
            return copied;
        }
        return copied+byte;
    }

    // Copy until a byte selected by stops, and consume that byte. EOF is placed
    // in delimiter[0] when reached. On a full output, leave the next byte unread.
    int read_until(int output[1024], int capacity, int stops[256], int delimiter[1]){
        int base;base=&output[0];
        if(capacity<0 || capacity>100000 || base<0 || base>100000-capacity){
            return BUFFERED_FILE_ERROR;
        }
        int copied;int byte;int status;copied=0;
        while(1==1){
            if(next==end){
                status=this.refill();
                if(status==BUFFERED_FILE_ERROR){return status;}
                if(status==BUFFERED_FILE_EOF){delimiter[0]=status;return copied;}
            }
            byte=buffer[next];
            if(stops[byte]!=0){next++;delimiter[0]=byte;return copied;}
            if(copied==capacity){return BUFFERED_FILE_FULL;}
            output[copied]=byte;
            next++;
            copied++;
        }
        return BUFFERED_FILE_ERROR;
    }

    int tell(){
        if(handle==0){return BUFFERED_FILE_ERROR;}
        int position;position=file_seek(handle,0,SEEK_CURRENT);
        if(position<0){return BUFFERED_FILE_ERROR;}
        return position-(end-next);
    }

    // SEEK_CURRENT uses the logical cursor before any unread buffered bytes.
    int seek(int offset, int origin){
        if(handle==0){return BUFFERED_FILE_ERROR;}
        if(origin==SEEK_CURRENT){
            int unread;unread=end-next;
            if(offset<(-9223372036854775808)+unread){return BUFFERED_FILE_ERROR;}
            offset-=unread;
        }
        int position;position=file_seek(handle,offset,origin);
        if(position>=0){end=0;next=0;}
        return position;
    }

    int close(){
        if(handle==0){return BUFFERED_FILE_ERROR;}
        int status;status=file_close(handle);
        this.init();
        return status;
    }
};

#endif
