#include <process.y>
#include <terminal.y>
#include <thread_group.y>

int square(int value){
    return value*value;
}

ThreadGroup group;
group.init();
int item;
for(item=1;item<=4;item++){
    if(group.start(&square,item)<0){
        group.wait();
        exit_process(1);
    }
}

int status;
status=group.wait_for(1000);
if(status!=0){
    group.wait();
    exit_process(2);
}

int value[1];
int sum;
sum=0;
for(item=0;item<group.size();item++){
    if(group.result(item,value)!=0){
        exit_process(3);
    }
    sum+=value[0];
}
group.clear();

Terminal output;
output.init(STREAM_STDOUT);
output.write_int(sum);
output.write_char(10);
