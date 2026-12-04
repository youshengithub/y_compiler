#ifndef __BYTE_FILE_Y__
#define __BYTE_FILE_Y__

#include <atomic_file.y>
#include <memory.y>

#define BYTE_WRITER_CHUNK 1024

class BufferedAtomicWriter{
    AtomicFile output;
    int data[BYTE_WRITER_CHUNK];
    int used;
    int active;
    int ready;
    int failed;

    void init(){
        output.init();
        used=0;
        active=0;
        ready=0;
        failed=0;
    }

    int begin(int path[1024], int length){
        if(active!=0 || output.begin(path,length)!=0){return -1;}
        used=0;
        active=1;
        ready=0;
        failed=0;
        return 0;
    }

    int flush(){
        if(active==0 || ready!=0 || failed!=0){return -1;}
        if(used==0){return 0;}
        if(output.write(data,used)!=used){failed=1;return -1;}
        used=0;
        return 0;
    }

    int write_byte(int byte){
        if(active==0 || ready!=0 || failed!=0 || byte<0 || byte>255){return -1;}
        if(used==BYTE_WRITER_CHUNK && this.flush()!=0){return -1;}
        data[used]=byte;
        used++;
        return 1;
    }

    // Validate the whole input before writing any of it.
    int write(int input[1024], int count){
        if(active==0 || ready!=0 || failed!=0 || count<0 || count>100000){return -1;}
        int start;start=&input[0];
        if(start<0 || start>100000-count){return -1;}
        if(count==0){return 0;}
        int i;
        for(i=0;i<count;i++){if(input[i]<0 || input[i]>255){return -1;}}
        if(count>=BYTE_WRITER_CHUNK){
            if(this.flush()!=0){return -1;}
            if(output.write(input,count)!=count){failed=1;return -1;}
            return count;
        }
        int prefix;prefix=BYTE_WRITER_CHUNK-used;
        if(prefix>count){prefix=count;}
        if(prefix>0){
            if(array_move(&data[used],input,prefix)!=prefix){return -1;}
            used+=prefix;
        }
        if(prefix<count){
            if(this.flush()!=0){return -1;}
            int remaining;remaining=count-prefix;
            if(array_move(data,&input[prefix],remaining)!=remaining){return -1;}
            used=remaining;
        }
        return count;
    }

    // Synchronize the staged bytes while leaving the target path untouched.
    int sync(){
        if(this.flush()!=0){return -1;}
        return output.sync();
    }

    int commit(){
        if(active==0 || failed!=0){return -1;}
        if(ready==0){
            if(this.flush()!=0){return -1;}
            ready=1;
        }
        if(output.commit()!=0){return -1;}
        active=0;
        return 0;
    }

    int abort(){
        int status;status=output.abort();
        if(status==0){active=0;used=0;}
        return status;
    }
};

#endif
