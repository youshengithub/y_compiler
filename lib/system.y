#ifndef __SYSTEM_Y__
#define __SYSTEM_Y__

#include <process.y>

int process_id(){
    asm("HOST process_id\n");
    return EAX;
}

int unix_millis(){
    asm("HOST unix_millis\n");
    return EAX;
}

int monotonic_millis(){
    asm("HOST monotonic_millis\n");
    return EAX;
}

int get_environment(int name[256], int length, int value[256], int capacity){
    asm("HOST get_environment\n");
    return EAX;
}

int sleep_millis(int milliseconds){
    asm("HOST sleep_millis\n");
    return EAX;
}

int host_platform(){
    asm("HOST host_platform\n");
    return EAX;
}

int args_count(){
    asm("HOST args_count\n");
    return EAX;
}

int read_arg(int index, int value[256], int capacity){
    asm("HOST read_arg\n");
    return EAX;
}

int working_directory(int value[256], int capacity){
    asm("HOST working_directory\n");
    return EAX;
}

#endif
