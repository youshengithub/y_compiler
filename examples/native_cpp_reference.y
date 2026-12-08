#include <process.y>

extern c i32 parse(cstr text,cstr format,...,out_i32 number) as sscanf;
extern cpp void exchange(ref_i32 first,ref_i32 second) as std::swap;

int text[4]="123";
int format[3]="%d";
int first;
int second=7;
if(parse(&text[0],3,&format[0],2,&first)!=1){exit_process(1);}
exchange(&first,&second);
outnum(first);out(32);outnum(second);out(10);
