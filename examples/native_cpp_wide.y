#include <process.y>
#include <stdio.y>
#include c <wchar.h>
#include cpp <string>

extern c u64 wide_length(wcstr text) as wcslen;
extern cpp ptr make_text(wide_span text) as new std::wstring;
extern cpp wcstr read_text(ptr self) as const_method std::wstring::c_str;
extern cpp void release_text(ptr self) as delete std::wstring;

int run_demo(){
    int input[4]="你好 🙂";
    int output[4];
    int object=make_text(&input[0],4);
    defer release_text(object);
    int count=read_text(object,&output[0],4);
    if(count!=4){return 1;}
    outnum(wide_length(&input[0],4));out(32);outnum(count);out(10);
    print_str(output,count);out(10);
    return 0;
}

exit_process(run_demo());
