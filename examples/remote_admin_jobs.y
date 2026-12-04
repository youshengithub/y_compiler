#ifndef __REMOTE_ADMIN_JOBS_Y__
#define __REMOTE_ADMIN_JOBS_Y__

#include "remote_admin_protocol.y"
#include <checksum.y>
#include <thread.y>

#define ADMIN_JOB_IDLE 0
#define ADMIN_JOB_RUNNING 1
#define ADMIN_JOB_DONE 2
#define ADMIN_JOB_CANCELLED 3
#define ADMIN_JOB_FAILED 4
#define ADMIN_JOB_CANCELLING 5

class AdminChecksumJob{
    Thread worker;
    AtomicInt completed;
    AtomicInt cancellation;
    int path[1024];int length;
    int id;int state;int expected;int digest;

    int init(){
        worker.init();
        id=0;state=ADMIN_JOB_IDLE;expected=0;digest=0-1;
        if(completed.init(0)!=0){return -1;}
        if(cancellation.init(0)!=0){completed.close();return -1;}
        return 0;
    }

    void refresh(){
        if(state!=ADMIN_JOB_RUNNING && state!=ADMIN_JOB_CANCELLING){return;}
        int result[1];int joined;
        joined=worker.try_join(result);
        if(joined==1){return;}
        if(joined==0 && result[0]>=0){state=ADMIN_JOB_DONE;digest=result[0];return;}
        if(joined==0 && result[0]== -2){state=ADMIN_JOB_CANCELLED;return;}
        state=ADMIN_JOB_FAILED;
    }

    int start(int source[1024],int count,int entry){
        this.refresh();
        if(state==ADMIN_JOB_RUNNING || state==ADMIN_JOB_CANCELLING){return ADMIN_BUSY;}
        FileInfo info;info.init();
        if(info.read_path(source,count)!=1 || info.kind()!=PATH_FILE){return ADMIN_UNAVAILABLE;}
        int size;size=info.size();
        if(size<0 || size>ADMIN_MAX_BYTES){return ADMIN_TOO_LARGE;}
        if(array_move(path,source,count)!=count || completed.store(0)!=0 || cancellation.store(0)!=0){
            return ADMIN_UNAVAILABLE;
        }
        length=count;
        path[length]=0;
        expected=size;
        digest=0-1;
        if(worker.start(entry,0)!=0){state=ADMIN_JOB_FAILED;return ADMIN_UNAVAILABLE;}
        id++;
        state=ADMIN_JOB_RUNNING;
        return ADMIN_OK;
    }

    void cancel(){
        this.refresh();
        if(state==ADMIN_JOB_RUNNING && cancellation.store(1)==0){state=ADMIN_JOB_CANCELLING;}
    }

    int report(int values[5]){
        this.refresh();
        int progress[1];
        if(completed.load(progress)!=0){return -1;}
        values[0]=id;values[1]=state;values[2]=progress[0];values[3]=expected;values[4]=digest;
        return 0;
    }

    int compute(int handle){
        Crc32 checksum;checksum.init();
        int data[2048];int count;int bytes;int stop[1];
        bytes=0;
        while(bytes<expected){
            if(cancellation.load(stop)!=0){return -1;}
            if(stop[0]!=0){return -2;}
            count=expected-bytes;
            if(count>2048){count=2048;}
            count=file_read(handle,data,count);
            if(count<=0 || checksum.update(data,count)!=count){return -1;}
            bytes+=count;
            if(completed.store(bytes)!=0){return -1;}
        }
        if(file_read(handle,data,1)!=0){return -1;}
        return checksum.digest();
    }

    int execute(){
        File input;input.init();
        if(input.open(path,length,FILE_READ_REGULAR)!=0){return -1;}
        int result;result=this.compute(input.handle);
        if(input.close()!=0){return -1;}
        return result;
    }

    void close(){
        this.cancel();
        if(worker.id()>0){int result[1];worker.join(result);}
        cancellation.close();completed.close();
    }
};

#endif
