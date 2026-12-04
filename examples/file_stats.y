#include <file.y>
#include <stdio.y>
#include <system.y>

int path[256];
int length;
length=read_arg(0,path,256);
if(length<=0){
    int usage[48]="usage: file_stats PATH";
    print_error(usage,48);
    print_error_char(10);
    exit_process(2);
}

File file;
file.init();
if(file.open(path,length,FILE_READ)!=0){
    int message[32]="could not open input";
    print_error(message,32);
    print_error_char(10);
    exit_process(1);
}

int data[256];
int size;
int bytes;
int line_feeds;
int i;
bytes=0;
line_feeds=0;
size=file.read(data,256);
while(size>0){
    bytes+=size;
    for(i=0;i<size;i++){
        if(data[i]==10){line_feeds++;}
    }
    size=file.read(data,256);
}
file.close();
if(size<0){
    int message[32]="could not read input";
    print_error(message,32);
    print_error_char(10);
    exit_process(1);
}

println_int(bytes);
println_int(line_feeds);
