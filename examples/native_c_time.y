#include <process.y>
#include <stdio.y>

extern pointer calendar as struct tm;
extern pointer calendar_view as const struct tm;
extern c calendar utc_time(in_i64 seconds) as gmtime;
extern c cstr_mut display_time(calendar_view instant) as asctime;

int epoch=0;
int instant;instant=utc_time(&epoch);
if(instant==0){exit_process(1);}
int text[32];
int count;count=display_time(instant,&text[0],32);
if(count<0){exit_process(2);}
print_str(text,count);
