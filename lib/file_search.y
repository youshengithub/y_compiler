#ifndef __FILE_SEARCH_Y__
#define __FILE_SEARCH_Y__

#include <file.y>
#include <memory.y>
#include <path.y>
#include <string.y>
#include <thread.y>

#define FILE_SEARCH_CAPACITY 1024
#define FILE_SEARCH_WAIT -2
#define FILE_SEARCH_SHORT -3
#define FILE_SEARCH_CANCELLED 1
#define FILE_SEARCH_INCOMPLETE 2

int file_search_cancelled(int token){
    int value[1];
    if(atomic_load(token,value)!=0){return -1;}
    return value[0];
}

int file_search_publish(int pipe, int path[1024], int length){
    if(channel_send(pipe,length)!=1){return -1;}
    int sent;int count;
    sent=0;
    while(sent<length){
        count=channel_send_batch(pipe,path,sent,length-sent);
        if(count<1){return -1;}
        sent+=count;
    }
    return 0;
}

int file_search_walk_prepared(int path[1024], int length, int pattern[256], int count,
                              int prefix[256], int token, int pipe, int depth){
    int status;status=file_search_cancelled(token);
    if(status!=0){return status;}
    Directory directory;directory.init();
    if(directory.open(path,length)!=0){return -1;}

    int name[256];int kind[1];int size;int child_length;int child_status;
    int incomplete;incomplete=0;
    while(status==0){
        size=directory.read(name,256,kind);
        if(size<0){
            incomplete=1;
            break;
        }
        if(size==0){break;}
        if(kind[0]==PATH_DIRECTORY || (kind[0]==PATH_FILE && string_find_prepared(name,size,pattern,count,prefix)>=0)){
            child_length=path_append_component(path,length,FILE_SEARCH_CAPACITY,name,size);
            if(child_length<0){
                incomplete=1;
            }else{
                if(kind[0]==PATH_DIRECTORY){
                    if(depth>=32){
                        incomplete=1;
                    }else{
                        child_status=file_search_walk_prepared(path,child_length,pattern,count,prefix,token,pipe,depth+1);
                        if(child_status==FILE_SEARCH_CANCELLED){status=child_status;}
                        if(child_status<0 || child_status==FILE_SEARCH_INCOMPLETE){incomplete=1;}
                    }
                }else{
                    if(file_search_publish(pipe,path,child_length)!=0){
                        status=file_search_cancelled(token);
                        if(status==0){status=-1;}
                    }
                }
                path[length]=0;
            }
        }
        if(status==0){status=file_search_cancelled(token);}
    }
    if(directory.close()!=0){incomplete=1;}
    if(status!=0){return status;}
    if(incomplete!=0){return FILE_SEARCH_INCOMPLETE;}
    return 0;
}

int file_search_walk(int path[1024], int length, int pattern[256], int count,
                     int token, int pipe, int depth){
    int prefix[256];
    if(count<0 || count>256){return -1;}
    string_prefix_table(pattern,count,prefix);
    return file_search_walk_prepared(path,length,pattern,count,prefix,token,pipe,depth);
}

class FileSearch{
    int pipe;
    int token;
    int gate;
    int length;
    int filled;
    int points[1024];

    void init(){
        pipe=0;
        token=0;
        gate=0;
        length=0;
        filled=0;
    }

    int open(){
        if(pipe!=0){return -1;}
        token=atomic_new(0);
        if(token<=0){token=0;return -1;}
        pipe=channel_new(256);
        if(pipe<=0){atomic_close(token);token=0;pipe=0;return -1;}
        gate=semaphore_new(1);
        if(gate<=0){
            channel_seal(pipe);channel_close(pipe);atomic_close(token);
            token=0;pipe=0;gate=0;
            return -1;
        }
        return 0;
    }

    // Run once per open, on the worker. The root and pattern are read-only.
    int scan(int root[1024], int root_length, int pattern[256], int count){
        if(semaphore_try_acquire(gate)!=1){return -1;}
        int status;status=-1;
        if(root_length>0 && root_length<FILE_SEARCH_CAPACITY && count>=0 && count<=256){
            int path[1024];
            if(array_move(path,root,root_length)==root_length){
                path[root_length]=0;
                status=file_search_walk(path,root_length,pattern,count,token,pipe,0);
            }
        }
        channel_seal(pipe);
        return status;
    }

    // Call only from the receiving thread. A short buffer retains the result.
    int try_next(int path[1024], int capacity){
        if(capacity<1 || pipe<=0){return -1;}
        int value[1];int status;
        if(length==0){
            status=channel_try_receive(pipe,value);
            if(status!=1){return status;}
            length=value[0];
            if(length<1 || length>=FILE_SEARCH_CAPACITY){length=0;return -1;}
        }
        while(filled<length){
            status=channel_try_receive_batch(pipe,points,filled,length-filled);
            if(status<=0){
                if(status!=FILE_SEARCH_WAIT){length=0;filled=0;}
                return status;
            }
            filled+=status;
        }
        if(capacity<=length){return FILE_SEARCH_SHORT;}
        int start;start=&path[0];
        if(start<0 || start>100000-length-1 || array_move(path,points,length)!=length){return -1;}
        path[length]=0;
        status=length;
        length=0;
        filled=0;
        return status;
    }

    int cancel(){
        if(atomic_store(token,1)!=0){return -1;}
        return channel_seal(pipe);
    }

    // Join the worker before closing. Close also handles an unused search.
    int close(){
        if(pipe<=0){return -1;}
        if(channel_seal(pipe)!=0 || channel_close(pipe)!=0){return -1;}
        atomic_close(token);
        semaphore_close(gate);
        this.init();
        return 0;
    }
};

#endif
