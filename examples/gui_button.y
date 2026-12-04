#include <gui.y>
#include <process.y>

Window window;window.init();
Label notice;notice.init();
Button confirm;confirm.init();
Button leave;leave.init();
int title[16]="Y 窗口";
int waiting[16]="点击确认";
int confirmed[16]="收到点击";
int ok[8]="确认";
int done[8]="关闭";
if(window.open(title,4,320,160)!=0){exit_process(1);}
if(notice.attach(window.id(),waiting,4)!=0){exit_process(1);}
if(confirm.attach(window.id(),ok,2,1)!=0){exit_process(1);}
if(leave.attach(window.id(),done,2,2)!=0){exit_process(1);}
int event;event=window.wait();
while(event>=0 && event!=2){
    if(event==1){notice.set_text(confirmed,4);}
    event=window.wait();
}
if(event==2){window.close();}
