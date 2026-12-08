#include <process.y>
#include c <windows.h>

extern scalar dword(u32) as DWORD;
extern record file_time(dword dwLowDateTime,dword dwHighDateTime) as FILETIME;
extern c dword process_id() as GetCurrentProcessId;
extern c ptr current_process() as GetCurrentProcess;
extern c i32 handle_count(ptr process,out_dword result) as GetProcessHandleCount;
extern c dword file_attributes(wcstr path) as GetFileAttributesW;
extern c void system_time(out_file_time result) as GetSystemTimeAsFileTime;

int current_directory[1]=".";
int attributes=file_attributes(&current_directory[0],1);
if(attributes==4294967295 || (attributes&16)==0){exit_process(1);}
int handles;
if(handle_count(current_process(),&handles)==0 || handles<=0){exit_process(2);}
int now[2];
system_time(&now[0]);
outnum(process_id()>0);out(32);outnum(attributes&16);out(32);outnum(handles>0);out(32);outnum(now[1]>0);out(10);
