#ifndef __THREAD_Y__
#define __THREAD_Y__

int thread_start(int entry, int argument){
    asm("SYS 64\n");
    return EAX;
}

int thread_join(int handle, int result[1]){
    asm("SYS 65\n");
    return EAX;
}

int thread_join_for(int handle, int result[1], int milliseconds){
    asm("SYS 109\n");
    return EAX;
}

int mutex_new(){
    asm("SYS 66\n");
    return EAX;
}

int mutex_lock(int handle){
    asm("SYS 67\n");
    return EAX;
}

int mutex_try_lock(int handle){
    asm("SYS 68\n");
    return EAX;
}

int mutex_unlock(int handle){
    asm("SYS 69\n");
    return EAX;
}

int mutex_close(int handle){
    asm("SYS 70\n");
    return EAX;
}

int atomic_new(int value){
    asm("SYS 71\n");
    return EAX;
}

int atomic_load(int handle, int result[1]){
    asm("SYS 72\n");
    return EAX;
}

int atomic_store(int handle, int value){
    asm("SYS 73\n");
    return EAX;
}

int atomic_add(int handle, int delta, int result[1]){
    asm("SYS 74\n");
    return EAX;
}

int atomic_compare_exchange(int handle, int expected, int desired, int observed[1]){
    asm("SYS 102\n");
    return EAX;
}

int atomic_close(int handle){
    asm("SYS 75\n");
    return EAX;
}

int semaphore_new(int count){
    asm("SYS 76\n");
    return EAX;
}

int semaphore_acquire(int handle){
    asm("SYS 77\n");
    return EAX;
}

int semaphore_try_acquire(int handle){
    asm("SYS 78\n");
    return EAX;
}

int semaphore_release(int handle){
    asm("SYS 79\n");
    return EAX;
}

int semaphore_close(int handle){
    asm("SYS 80\n");
    return EAX;
}

int channel_new(int capacity){
    asm("SYS 81\n");
    return EAX;
}

int channel_send(int handle, int value){
    asm("SYS 82\n");
    return EAX;
}

int channel_try_send(int handle, int value){
    asm("SYS 83\n");
    return EAX;
}

int channel_receive(int handle, int result[1]){
    asm("SYS 84\n");
    return EAX;
}

int channel_try_receive(int handle, int result[1]){
    asm("SYS 85\n");
    return EAX;
}

int channel_seal(int handle){
    asm("SYS 86\n");
    return EAX;
}

int channel_close(int handle){
    asm("SYS 87\n");
    return EAX;
}

int mutex_lock_for(int handle, int milliseconds){
    asm("SYS 88\n");
    return EAX;
}

int semaphore_acquire_for(int handle, int milliseconds){
    asm("SYS 89\n");
    return EAX;
}

int channel_send_for(int handle, int value, int milliseconds){
    asm("SYS 90\n");
    return EAX;
}

int channel_receive_for(int handle, int result[1], int milliseconds){
    asm("SYS 91\n");
    return EAX;
}

int thread_try_join(int handle, int result[1]){
    asm("SYS 92\n");
    return EAX;
}

int channel_send_batch(int handle, int data[1024], int offset, int count){
    asm("SYS 93\n");
    return EAX;
}

int channel_try_receive_batch(int handle, int data[1024], int offset, int capacity){
    asm("SYS 94\n");
    return EAX;
}

int channel_send_record(int handle, int record[256], int cells){
    asm("SYS 103\n");
    return EAX;
}

int channel_receive_record(int handle, int data[255], int capacity, int length[1]){
    asm("SYS 104\n");
    return EAX;
}

int channel_receive_record_for(int handle, int data[255], int capacity, int length[1], int milliseconds){
    asm("SYS 105\n");
    return EAX;
}

class Thread{
    int handle;

    void init(){
        handle=0;
    }

    int start(int entry, int argument){
        if(handle>0){return -1;}
        handle=thread_start(entry,argument);
        if(handle<=0){return -1;}
        return 0;
    }

    int id(){
        return handle;
    }

    int join(int result[1]){
        if(handle<=0){return -1;}
        int status;status=thread_join(handle,result);
        if(status!=-1){handle=0;}
        return status;
    }

    // Return 1 on timeout, keeping the result and handle for another attempt.
    int join_for(int result[1],int milliseconds){
        if(handle<=0){return -1;}
        int status;status=thread_join_for(handle,result,milliseconds);
        if(status==0 || status==-2){handle=0;}
        return status;
    }

    int try_join(int result[1]){
        if(handle<=0){return -1;}
        int status;status=thread_try_join(handle,result);
        if(status==0 || status==-2){handle=0;}
        return status;
    }
};

class Mutex{
    int handle;

    int init(){
        handle=mutex_new();
        if(handle<=0){return -1;}
        return 0;
    }

    int id(){
        return handle;
    }

    int lock(){
        return mutex_lock(handle);
    }

    int try_lock(){
        return mutex_try_lock(handle);
    }

    int lock_for(int milliseconds){
        return mutex_lock_for(handle,milliseconds);
    }

    int unlock(){
        return mutex_unlock(handle);
    }

    int close(){
        int status;status=mutex_close(handle);
        if(status==0){handle=0;}
        return status;
    }
};

class AtomicInt{
    int handle;

    int init(int value){
        handle=atomic_new(value);
        if(handle<=0){return -1;}
        return 0;
    }

    int id(){
        return handle;
    }

    int load(int result[1]){
        return atomic_load(handle,result);
    }

    int store(int value){
        return atomic_store(handle,value);
    }

    int add(int delta, int result[1]){
        return atomic_add(handle,delta,result);
    }

    // Return 1 if replaced, 0 on mismatch, or -1 on error. Report the prior value.
    int compare_exchange(int expected,int desired,int observed[1]){
        return atomic_compare_exchange(handle,expected,desired,observed);
    }

    int close(){
        int status;status=atomic_close(handle);
        if(status==0){handle=0;}
        return status;
    }
};

class Semaphore{
    int handle;

    int init(int count){
        handle=semaphore_new(count);
        if(handle<=0){return -1;}
        return 0;
    }

    int id(){
        return handle;
    }

    int acquire(){
        return semaphore_acquire(handle);
    }

    int try_acquire(){
        return semaphore_try_acquire(handle);
    }

    int acquire_for(int milliseconds){
        return semaphore_acquire_for(handle,milliseconds);
    }

    int release(){
        return semaphore_release(handle);
    }

    int close(){
        int status;status=semaphore_close(handle);
        if(status==0){handle=0;}
        return status;
    }
};

class IntChannel{
    int handle;

    int init(int capacity){
        handle=channel_new(capacity);
        if(handle<=0){return -1;}
        return 0;
    }

    int id(){
        return handle;
    }

    int send(int value){
        return channel_send(handle,value);
    }

    int try_send(int value){
        return channel_try_send(handle,value);
    }

    int send_for(int value, int milliseconds){
        return channel_send_for(handle,value,milliseconds);
    }

    int receive(int result[1]){
        return channel_receive(handle,result);
    }

    int try_receive(int result[1]){
        return channel_try_receive(handle,result);
    }

    int receive_for(int result[1], int milliseconds){
        return channel_receive_for(handle,result,milliseconds);
    }

    // Wait for space, then enqueue as many items as fit.
    int send_batch(int data[1024], int offset, int count){
        return channel_send_batch(handle,data,offset,count);
    }

    // Read available items, -2 while empty and open, or 0 at end of stream.
    int try_receive_batch(int data[1024], int offset, int capacity){
        return channel_try_receive_batch(handle,data,offset,capacity);
    }

    int seal(){
        return channel_seal(handle);
    }

    int close(){
        int status;status=channel_close(handle);
        if(status==0){handle=0;}
        return status;
    }
};

int barrier_new(int participants){
    asm("SYS 95\n");
    return EAX;
}

int barrier_wait(int handle, int milliseconds){
    asm("SYS 96\n");
    return EAX;
}

int barrier_reset(int handle){
    asm("SYS 97\n");
    return EAX;
}

int barrier_cancel(int handle){
    asm("SYS 98\n");
    return EAX;
}

int barrier_close(int handle){
    asm("SYS 99\n");
    return EAX;
}

class Barrier{
    int handle;

    int init(int participants){
        handle=barrier_new(participants);
        if(handle<0){handle=0;return -1;}
        return 0;
    }

    int id(){
        return handle;
    }

    int wait(){
        return barrier_wait(handle,-1);
    }

    int wait_for(int milliseconds){
        return barrier_wait(handle,milliseconds);
    }

    int cancel(){
        return barrier_cancel(handle);
    }

    int reset(){
        return barrier_reset(handle);
    }

    int close(){
        int status;status=barrier_close(handle);
        if(status==0){handle=0;}
        return status;
    }
};

#endif
