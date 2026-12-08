#include <process.y>

extern cpp ptr string_new() as new std::string;
extern cpp void string_push(ptr self,char value) as method std::string::push_back;
extern cpp u64 string_size(ptr self) as const_method std::string::size;
extern cpp bool string_empty(ptr self) as const_method std::string::empty;
extern cpp u64 string_find(ptr self,char value,u64 start) as const_method std::string::find;
extern cpp void string_clear(ptr self) as method std::string::clear;
extern cpp void string_delete(ptr self) as delete std::string;

int run_demo(){
    int text;text=string_new();
    if(text==0){return 1;}
    defer string_delete(text);
    if(string_empty(text)!=1){return 2;}
    string_push(text,65);
    string_push(text,66);
    outnum(string_size(text));out(32);
    outnum(string_find(text,66,0));out(32);
    string_clear(text);
    outnum(string_empty(text));out(10);
    return 0;
}

exit_process(run_demo());
