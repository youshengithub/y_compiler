#ifndef __THREAD_GROUP_Y__
#define __THREAD_GROUP_Y__

#include <thread.y>
#include <stopwatch.y>

#define THREAD_GROUP_CAPACITY 32

class ThreadGroup{
    int handles[THREAD_GROUP_CAPACITY];
    int states[THREAD_GROUP_CAPACITY];
    int values[THREAD_GROUP_CAPACITY];
    int count;
    int pending;

    void init(){
        count=0;
        pending=0;
    }

    // Return the new zero-based slot, or -1 if a task could not start.
    int start(int entry,int argument){
        if(count>=THREAD_GROUP_CAPACITY){return -1;}
        int handle;
        handle=thread_start(entry,argument);
        if(handle<=0){return -1;}
        handles[count]=handle;
        states[count]=1;
        pending++;
        count++;
        return count-1;
    }

    int size(){
        return count;
    }

    int pending_count(){
        return pending;
    }

    // 1 awaits collection, 0 is complete, -2 is a worker fault, and -1 is an invalid slot.
    int status(int index){
        if(index<0 || index>=count){return -1;}
        return states[index];
    }

    int result(int index,int output[1]){
        int state;
        state=this.status(index);
        if(state!=0){return state;}
        output[0]=values[index];
        return 0;
    }

    int collect(int milliseconds){
        if(milliseconds<(-1) || milliseconds>2147483647){return -1;}
        Deadline deadline;
        deadline.init();
        if(milliseconds>=0 && deadline.start(milliseconds)!=0){return -1;}

        int i;
        int state;
        int remaining;
        int result[1];
        for(i=0;i<count;i++){
            if(states[i]!=1){continue;}
            if(milliseconds>=0){
                remaining=deadline.remaining();
                if(remaining<0){return -1;}
                state=thread_join_for(handles[i],result,remaining);
            }else{
                state=thread_join(handles[i],result);
            }
            if(state==1){continue;}
            if(state==(-1)){return -1;}
            states[i]=state;
            if(state==0){values[i]=result[0];}
            pending--;
        }
        if(pending>0){return 1;}
        return 0;
    }

    int wait(){
        return this.collect(-1);
    }

    // All pending slots share this call's budget. Completed slots stay queryable after timeout.
    int wait_for(int milliseconds){
        if(milliseconds<0){return -1;}
        return this.collect(milliseconds);
    }

    int clear(){
        if(pending!=0){return -1;}
        count=0;
        return 0;
    }
};

#endif
