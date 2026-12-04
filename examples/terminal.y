#include <stdio.y>
#include <process.y>

int prompt[32]="Enter your name: ";
print_str(prompt,32);
int name[64];
int count;
count=read_line(name,64);
if(count<0){
    exit_process(1);
}
int greeting[16]="Hello, ";
print_str(greeting,16);
print_str(name,64);
println();
