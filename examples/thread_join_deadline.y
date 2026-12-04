#include <process.y>
#include <terminal.y>
#include <thread.y>

Semaphore permit;
Thread worker;

int compute(int value){
    if(permit.acquire_for(3000)!=1){
        return -1;
    }
    return value*2;
}

Terminal output;
output.init(STREAM_STDOUT);
if(permit.init(0)!=0){
    exit_process(1);
}
worker.init();
if(worker.start(&compute,21)!=0){
    permit.close();
    exit_process(1);
}

int answer[1];
if(worker.join_for(answer,25)!=1){
    exit_process(2);
}

if(permit.release()!=0){
    exit_process(2);
}
if(worker.join_for(answer,3000)!=0 || permit.close()!=0){
    exit_process(3);
}

output.write_int(answer[0]);
output.write_char(10);
