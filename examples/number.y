#include <stdio.y>
#include <process.y>

int prompt[32]="Enter an integer: ";
int error[40]="Expected a signed 64-bit integer";
int value[1];
int status;
print_str(prompt,32);
status=try_read_int(value);
if(status<0){
    exit_process(1);
}
if(status==0){
    print_error(error,40);
    print_error_char(10);
    exit_process(2);
}
println_int(value[0]);
