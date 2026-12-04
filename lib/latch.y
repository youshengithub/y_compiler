#ifndef __LATCH_Y__
#define __LATCH_Y__

#include <thread.y>

class CountDownLatch{
    AtomicInt count;
    IntChannel done;

    int init(int remaining){
        if(remaining<0 || count.id()>0 || done.id()>0){return -1;}
        if(count.init(remaining)!=0){return -1;}
        if(done.init(1)!=0){count.close();return -1;}
        if(remaining==0 && done.seal()!=0){count.close();return -1;}
        return 0;
    }

    int remaining(){
        int observed[1];
        if(count.load(observed)!=0){return -1;}
        return observed[0];
    }

    // Return 1 when this call opens the latch, 0 while work remains, or -1.
    int count_down(int amount){
        if(amount<1){return -1;}
        int seen[1];
        if(count.load(seen)!=0){return -1;}
        int left;int status;
        while(seen[0]>=amount){
            left=seen[0]-amount;
            status=count.compare_exchange(seen[0],left,seen);
            if(status<0){return -1;}
            if(status==1){
                if(left>0){return 0;}
                if(done.seal()!=0){return -1;}
                return 1;
            }
        }
        return -1;
    }

    int wait(){
        int unused[1];
        if(done.receive(unused)!=0){return -1;}
        return 1;
    }

    // Return 1 when open, 0 when the deadline elapses, or -1 on error.
    int wait_for(int milliseconds){
        int unused[1];int status;
        status=done.receive_for(unused,milliseconds);
        if(status==0){return 1;}
        if(status==(-2)){return 0;}
        return -1;
    }

    // Join every worker that accesses the latch before closing it.
    int close(){
        if(done.close()!=0){return -1;}
        return count.close();
    }
};

#endif
