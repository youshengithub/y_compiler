#include <file_search.y>

FileSearch search;search.init();
int root[1024];int pattern[256];int root_length;int count;

int scan_files(int ignored){
    return search.scan(root,root_length,pattern,count);
}

root_length=read_arg(0,root,1024);
count=read_arg(1,pattern,256);
if(args_count()!=2 || root_length<=0 || count<0){exit_process(2);}
if(search.open()!=0){exit_process(1);}

Thread worker;worker.init();
if(worker.start(&scan_files,0)!=0){search.close();exit_process(1);}

int path[1024];int length;int i;
int result[1];int joined;int status;
joined=1;
length=FILE_SEARCH_WAIT;
while(length!=0){
    length=search.try_next(path,1024);
    if(length>0){
        for(i=0;i<length;i++){out(path[i]);}
        out(10);
    }else{
        if(length==FILE_SEARCH_WAIT){
            if(joined==1){
                joined=worker.try_join(result);
                if(joined<0){search.cancel();}
            }
            sleep_millis(1);
        }else{
            if(length<0){search.cancel();break;}
        }
    }
}

if(joined==1){joined=worker.join(result);}
status=result[0];
if(search.close()!=0 || joined!=0 || length<0 || status<0){exit_process(1);}
if(status==FILE_SEARCH_INCOMPLETE){exit_process(3);}
