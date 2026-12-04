#ifndef __PROCESS_Y__
#define __PROCESS_Y__

// 结束程序，把状态值的低 8 位返回给调用进程。
void exit_process(int status){
    asm("EXIT $0\n");
}

#endif
