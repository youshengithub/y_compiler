#include <process.y>
#include <stdio.y>
#include <string.y>
#include <system.y>
#include <utf8.y>

extern cpp ptr analysis_start(cells_in bytes) as yc_example::start_analysis;
extern cpp i32 analysis_poll(ptr handle, cells_out metadata, cells_out text) as yc_example::poll_analysis;
extern cpp void analysis_close(ptr handle) as yc_example::close_analysis;

int run_demo(){
    int input[16]="Y 和 C++ 🙂";
    int points;points=strlen(input,16);
    input[points]=10;
    points++;
    int bytes[64];
    int count;count=utf8_encode(input,points,bytes,64);
    if(count<0){return 1;}

    int job;job=analysis_start(&bytes[0],count);
    if(job==0){return 2;}
    defer analysis_close(job);

    int summary[2];
    int output[64];
    summary[0]=-9;
    output[0]=-9;
    int deadline;deadline=monotonic_millis()+5000;
    int status;status=0;
    while(status==0 && monotonic_millis()<deadline){
        status=analysis_poll(job,&summary[0],2,&output[0],1);
        if(status==0){sleep_millis(1);}
    }
    // The short read leaves both output arrays and the pending result available.
    if(status!=(-2) || summary[0]!=(-9) || output[0]!=(-9)){return 3;}
    status=analysis_poll(job,&summary[0],2,&output[0],64);
    if(status!=1 || summary[0]!=count || summary[1]!=1){return 4;}
    if(analysis_poll(job,&summary[0],2,&output[0],64)!=0){return 5;}

    int decoded[16];
    if(utf8_decode(output,summary[0],decoded,16)!=points){return 6;}
    print_str(decoded,16);
    print_int(summary[0]);out(32);println_int(summary[1]);
    return 0;
}

exit_process(run_demo());
