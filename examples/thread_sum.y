#include <thread.y>
#include <system.y>
#include <process.y>
Semaphore ready;ready.init(0);
Semaphore release_workers;release_workers.init(0);
Mutex gate;gate.init();
AtomicInt total;total.init(0);
int unchanged;unchanged=90;

int contribute(int n){
    int seen[1];
    ready.release();
    release_workers.acquire();
    gate.lock();
    total.load(seen);
    sleep_millis(1);
    total.store(seen[0]+n);
    gate.unlock();
    unchanged=unchanged+1;
    return n*2;
}

Thread first;first.init();
Thread second;second.init();
int result[1];int other[1];int combined[1];
if(first.start(&contribute,3)!=0){exit_process(2);}
if(second.start(&contribute,8)!=0){exit_process(3);}
ready.acquire();
ready.acquire();
outnum(total.load(combined));outnum(combined[0]);out(32);
release_workers.release();
release_workers.release();
outnum(first.join(result));outnum(second.join(other));out(32);
total.load(combined);
outnum(result[0]);out(32);outnum(other[0]);out(32);
outnum(combined[0]);out(32);outnum(unchanged);out(10);
total.close();gate.close();ready.close();release_workers.close();
