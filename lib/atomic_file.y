#ifndef __ATOMIC_FILE_Y__
#define __ATOMIC_FILE_Y__

#include <file.y>
#include <string.y>
#include <system.y>

#define ATOMIC_FILE_EMPTY 0
#define ATOMIC_FILE_WRITING 1
#define ATOMIC_FILE_READY 2
#define ATOMIC_FILE_DISCARD 3

class AtomicFile{
    File staging;
    int target[1024];
    int temporary[1024];
    int target_length;
    int temporary_length;
    int state;

    void init(){
        staging.init();
        state=ATOMIC_FILE_EMPTY;
    }

    int begin(int path[1024], int length){
        if(state!=ATOMIC_FILE_EMPTY || length<1 || length>=1024){return -1;}
        int kind;kind=file_path_kind(path,length);
        if(kind<0 || kind==PATH_DIRECTORY){return -1;}

        int windows;windows=host_platform();
        int parent;parent=0;
        if(windows==1 && length>=2 && path[1]==58){parent=2;}
        int i;int point;
        for(i=0;i<length;i++){
            point=path[i];
            target[i]=point;
            if(point==47 || (windows==1 && point==92)){parent=i+1;}
        }
        if(parent>=length){return -1;}
        target[length]=0;
        target_length=length;

        int tag[12]=".yc-tmp-";
        // Use a different first character from the destination's file name.
        if(target[parent]==46){tag[0]=126;}
        int pid[21];int tick[21];int sequence[21];
        int pid_length;pid_length=int_to_str_checked(process_id(),pid,21);
        int tick_length;tick_length=int_to_str_checked(monotonic_millis(),tick,21);
        int prefix;prefix=parent+8+pid_length+1+tick_length+1;
        if(pid_length<1 || tick_length<1 || prefix+2>=1024){return -1;}

        int at;at=0;
        for(i=0;i<parent;i++){temporary[at]=target[i];at++;}
        for(i=0;i<8;i++){temporary[at]=tag[i];at++;}
        for(i=0;i<pid_length;i++){temporary[at]=pid[i];at++;}
        temporary[at]=45;at++;
        for(i=0;i<tick_length;i++){temporary[at]=tick[i];at++;}
        temporary[at]=45;at++;

        int attempt;int digits;
        for(attempt=0;attempt<32;attempt++){
            digits=int_to_str_checked(attempt,sequence,21);
            for(i=0;i<digits;i++){temporary[at+i]=sequence[i];}
            temporary_length=at+digits;
            temporary[temporary_length]=0;
            if(staging.open(temporary,temporary_length,FILE_CREATE_NEW)==0){
                state=ATOMIC_FILE_WRITING;
                return 0;
            }
        }
        return -1;
    }

    int write(int data[256], int count){
        if(state!=ATOMIC_FILE_WRITING){return -1;}
        return staging.write(data,count);
    }

    int write_text(int points[256], int count){
        if(state!=ATOMIC_FILE_WRITING){return -1;}
        return staging.write_text(points,count);
    }

    int sync(){
        if(state!=ATOMIC_FILE_WRITING){return -1;}
        return staging.sync();
    }

    int commit(){
        if(state==ATOMIC_FILE_WRITING){
            if(staging.close()!=0){state=ATOMIC_FILE_DISCARD;return -1;}
            state=ATOMIC_FILE_READY;
        }
        if(state!=ATOMIC_FILE_READY){return -1;}
        if(file_replace_path(temporary,temporary_length,target,target_length)!=0){return -1;}
        state=ATOMIC_FILE_EMPTY;
        return 0;
    }

    int abort(){
        if(state==ATOMIC_FILE_EMPTY){return 0;}
        int status;status=0;
        if(state==ATOMIC_FILE_WRITING){status=staging.close();}
        state=ATOMIC_FILE_DISCARD;
        if(file_remove_path(temporary,temporary_length)!=0 &&
           file_path_kind(temporary,temporary_length)!=PATH_MISSING){return -1;}
        state=ATOMIC_FILE_EMPTY;
        return status;
    }
};

#endif
