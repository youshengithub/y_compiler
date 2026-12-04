#ifndef __FILE_COPY_Y__
#define __FILE_COPY_Y__

#include <atomic_file.y>
#include <byte_buffer.y>
#include <thread.y>

#define COPY_FILE_CANCELLED -2
#define COPY_FILE_CHUNK 65536

class FileCopy{
    // The destination is published only after a fully successful read and write.
    // Supply 0 for token, or an AtomicInt handle that becomes nonzero to cancel.
    int run(int source[1024],int source_count,int target[1024],int target_count,int token){
        File input;input.init();
        if(input.open(source,source_count,FILE_READ)!=0){return -1;}
        ByteBuffer buffer;buffer.init();
        if(buffer.open(COPY_FILE_CHUNK)!=0){input.close();return -1;}
        defer buffer.close();
        AtomicFile output;output.init();
        if(output.begin(target,target_count)!=0){input.close();return -1;}
        defer output.abort();
        int amount;int total;int state;int cancelled[1];
        total=0;state=0;
        while(1){
            if(token!=0){
                if(atomic_load(token,cancelled)!=0){state=-1;break;}
                if(cancelled[0]!=0){state=COPY_FILE_CANCELLED;break;}
            }
            if(buffer.resize(0)!=0){state=-1;break;}
            amount=buffer.append_file(input.handle,COPY_FILE_CHUNK);
            if(amount==0){break;}
            if(amount<0 || amount>9223372036854775807-total ||
               buffer.write_file(output.staging.handle,0,amount)!=amount){
                state=-1;break;
            }
            total+=amount;
        }
        if(input.close()!=0 && state==0){state=-1;}
        if(state==0 && token!=0){
            if(atomic_load(token,cancelled)!=0){state=-1;}
            else{if(cancelled[0]!=0){state=COPY_FILE_CANCELLED;}}
        }
        if(state==0 && output.commit()==0){return total;}
        if(state==0){return -1;}
        return state;
    }
};

#endif
