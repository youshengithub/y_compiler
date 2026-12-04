#include <gui.y>
#include <thread.y>
#include <system.y>
#include <string.y>
#include <process.y>

#define WORK_STEPS 20

IntChannel replies;
AtomicInt completed;
AtomicInt cancelled;
if(replies.init(1)!=0 || completed.init(0)!=0 || cancelled.init(0)!=0){exit_process(1);}

int square_in_background(int number){
    int step;int stop[1];
    for(step=1;step<=WORK_STEPS;step++){
        if(sleep_millis(40)!=0 || cancelled.load(stop)!=0){return -1;}
        if(stop[0]!=0){return 0;}
        if(completed.store(step)!=0){return -1;}
    }
    return replies.send(number*number);
}

Window window;window.init();
Label status;status.init();
ProgressBar progress;progress.init();
Panel buttons;buttons.init();
Button start;start.init();
Button stop;stop.init();
Thread worker;worker.init();

int title[16]="后台计算";
int idle[16]="等待点击";
int busy[16]="正在计算";
int failed[16]="线程失败";
int start_text[8]="开始";
int stop_text[8]="关闭";
if(window.open(title,4,320,150)!=0){exit_process(1);}
if(status.attach(window.id(),idle,4)!=0 || progress.attach(window.id(),WORK_STEPS)!=0){exit_process(1);}
if(buttons.attach(window.id(),GUI_HORIZONTAL)!=0 ||
   start.attach(buttons.id(),start_text,2,1)!=0 ||
   stop.attach(buttons.id(),stop_text,2,2)!=0){exit_process(1);}

int pending;pending=0;
int event;event=0;
int result[1];int thread_status[1];int step[1];int screen[21];int length;
int joined;
while(event>=0 && event!=2){
    if(pending==1){event=window.wait_for(10);}
    else{event=window.wait();}
    if(event==1 && pending==0){
        completed.store(0);
        progress.set(0);
        if(worker.start(&square_in_background,7)==0){
            pending=1;
            start.set_enabled(0);
            status.set_text(busy,4);
        }else{
            status.set_text(failed,4);
        }
    }
    if(pending==1 && event>=0 && event!=2){
        if(completed.load(step)==0 && progress.value()!=step[0]){progress.set(step[0]);}
        joined=worker.try_join(thread_status);
        if(joined!=1){
            pending=0;
            start.set_enabled(1);
            if(joined==0 && thread_status[0]==1 && replies.try_receive(result)==1){
                progress.set(WORK_STEPS);
                length=int_to_str_checked(result[0],screen,21);
                status.set_text(screen,length);
                outnum(result[0]);out(10);
            }else{
                status.set_text(failed,4);
            }
        }
    }
}
if(pending==1){cancelled.store(1);worker.join(thread_status);}
if(event==2){window.close();}
replies.seal();
replies.close();
completed.close();
cancelled.close();
