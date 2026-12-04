#ifndef __SYSTEM_Y__
#define __SYSTEM_Y__

#include <process.y>

int process_id(){
    asm("SYS 16\n");
    return EAX;
}

int unix_millis(){
    asm("SYS 17\n");
    return EAX;
}

int monotonic_millis(){
    asm("SYS 18\n");
    return EAX;
}

int get_environment(int name[256], int length, int value[256], int capacity){
    asm("SYS 19\n");
    return EAX;
}

int sleep_millis(int milliseconds){
    asm("SYS 20\n");
    return EAX;
}

int host_platform(){
    asm("SYS 21\n");
    return EAX;
}

int args_count(){
    asm("SYS 22\n");
    return EAX;
}

int read_arg(int index, int value[256], int capacity){
    asm("SYS 23\n");
    return EAX;
}

int working_directory(int value[256], int capacity){
    asm("SYS 25\n");
    return EAX;
}

#endif
