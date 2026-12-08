#include <process.y>
#include <stdio.y>
#include <string.y>

extern c u64 utf8_size(cstr text) as strlen;
extern cpp ptr string_new(utf8 text) as new std::string;
extern cpp cstr string_read(ptr self) as const_method std::string::c_str;
extern cpp void string_delete(ptr self) as delete std::string;

int run_demo(){
    int text[16]="你好 🙂";
    int count;count=strlen(text,16);
    int bytes;bytes=utf8_size(&text[0],count);
    int object;object=string_new(&text[0],count);
    if(object==0){return 1;}
    defer string_delete(object);

    int result[16];
    result[0]=99;
    if(string_read(object,&result[0],count-1)!=(-2) || result[0]!=99){return 2;}
    int got;got=string_read(object,&result[0],16);
    if(got!=count){return 3;}
    for(int i=0;i<count;i++){
        if(result[i]!=text[i]){return 4;}
    }
    outnum(bytes);out(32);outnum(got);out(10);
    print_str(result,got);out(10);
    return 0;
}

exit_process(run_demo());
