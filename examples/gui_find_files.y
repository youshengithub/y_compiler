#include <file_search.y>
#include <gui.y>
#include <terminal.y>
#include <text_builder.y>

#define SEARCH_DISPLAY_LIMIT 500

Window window;window.init();
Panel buttons;buttons.init();
TextField folder;folder.init();
TextField filter;filter.init();
Label folder_caption;folder_caption.init();
Label filter_caption;filter_caption.init();
Label status;status.init();
Button start;start.init();
Button cancel;cancel.init();
Button quit;quit.init();
ListBox rows;rows.init();
Terminal console;console.init(STREAM_STDOUT);
FileSearch search;search.init();
Thread worker;worker.init();

int root[1024];int pattern[256];int root_length;int pattern_length;
int active;active=0;
int hits;
int joined;
int worker_status[1];
int drained;
int current[1024];

int scan_files(int ignored){
    return search.scan(root,root_length,pattern,pattern_length);
}

void report(int code){
    if(code==0){int message[32]="Enter a path and filename";status.set_text(message,25);}
    if(code==1){int message[32]="Searching...";status.set_text(message,12);}
    if(code==2){int message[32]="Cancelling...";status.set_text(message,13);}
    if(code==3){int message[32]="Cancelled";status.set_text(message,9);}
    if(code==4){int message[32]="Search failed";status.set_text(message,13);}
}

void report_matches(int incomplete){
    StringBuilder summary;summary.init();
    int matches[16]=" matches";
    summary.append_int(hits);
    if(hits==1){summary.append(matches,6);}else{summary.append(matches,8);}
    if(incomplete==1){
        int partial[32]=" (incomplete)";
        summary.append(partial,13);
    }
    if(hits>SEARCH_DISPLAY_LIMIT){
        int first[16]=" (first ";int shown[16]=" shown)";
        summary.append(first,8);
        summary.append_int(SEARCH_DISPLAY_LIMIT);
        summary.append(shown,7);
    }
    int message[96];int length;
    length=summary.copy_to(message,96);
    if(length>=0){status.set_text(message,length);}
}

int begin_search(){
    root_length=folder.read(root,1024);
    pattern_length=filter.read(pattern,256);
    if(root_length<1 || pattern_length<0){return -1;}
    if(search.open()!=0){return -1;}
    if(worker.start(&scan_files,0)!=0){search.close();return -1;}
    rows.clear();
    drained=0;
    hits=0;
    joined=1;
    active=1;
    start.set_enabled(0);cancel.set_enabled(1);
    folder.set_enabled(0);filter.set_enabled(0);
    report(1);
    return 0;
}

void take_results(){
    int i;int length;
    for(i=0;i<16 && drained==0;i++){
        length=search.try_next(current,1024);
        if(length==FILE_SEARCH_WAIT){break;}
        if(length<=0){
            if(length<0){search.cancel();}
            drained=1;
            break;
        }
        if(hits<SEARCH_DISPLAY_LIMIT){rows.append(current,length);}
        hits++;
    }
    if(joined==1){
        joined=worker.try_join(worker_status);
        if(joined<0){search.cancel();}
    }
    if(joined==1 || drained==0){return;}
    search.close();
    active=0;
    start.set_enabled(1);cancel.set_enabled(0);
    folder.set_enabled(1);filter.set_enabled(1);
    if(joined!=0 || worker_status[0]<0){report(4);return;}
    if(worker_status[0]==FILE_SEARCH_CANCELLED){report(3);return;}
    if(worker_status[0]==FILE_SEARCH_INCOMPLETE){report_matches(1);}
    else{report_matches(0);}
}

root_length=read_arg(0,root,1024);
if(root_length<1){root[0]=46;root_length=1;}
pattern_length=read_arg(1,pattern,256);
if(pattern_length<0){pattern_length=0;}
int title[16]="Y File Search";
int root_label[16]="Folder";
int pattern_label[32]="Filename contains";
int start_label[16]="Search";
int cancel_label[16]="Cancel";
int quit_label[16]="Close";
int empty[1];
if(window.open(title,13,720,460)!=0){
    Terminal errors;
    errors.init(STREAM_STDERR);
    int message[128]="Cannot open file search window. Check Tcl/Tk and the display, or run yc examples/find_files.y.";
    errors.write_line(message,128);
    exit_process(1);
}
if(folder_caption.attach(window.id(),root_label,6)!=0 ||
   folder.attach(window.id(),root,root_length,1)!=0 ||
   filter_caption.attach(window.id(),pattern_label,17)!=0 ||
   filter.attach(window.id(),pattern,pattern_length,1)!=0 ||
   buttons.attach(window.id(),GUI_HORIZONTAL)!=0 ||
   start.attach(buttons.id(),start_label,6,1)!=0 ||
   cancel.attach(buttons.id(),cancel_label,6,2)!=0 ||
   quit.attach(buttons.id(),quit_label,5,4)!=0 ||
   status.attach(window.id(),empty,0)!=0 ||
   rows.attach(window.id(),3)!=0 || cancel.set_enabled(0)!=0){exit_process(1);}
report(0);
filter.focus();

int event;int length;
event=0;
while(event>=0 && event!=4){
    if(active==1){event=window.wait_for(8);}
    else{event=window.wait();}
    if(event<0 || event==4){break;}
    if(event==1 && active==0){if(begin_search()!=0){report(4);}}
    if(event==2 && active==1){cancel.set_enabled(0);search.cancel();report(2);}
    if(event==3){
        length=rows.read(rows.selected(),current,1024);
        if(length>=0){console.write_line(current,length);console.flush();}
    }
    if(active==1){take_results();}
}

if(active==1){
    search.cancel();
    if(joined==1){worker.join(worker_status);}
    search.close();
}
if(event==4){window.close();}
