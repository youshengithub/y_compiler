#include <string.y>

extern c i32 print_number(cstr format,...,i8 integer,f32 number) as printf;

int format[16]="%d %.2f";
int length;length=strlen(format,16);
format[length]=10;
print_number(&format[0],length+1,-7,f32bits(1.25));
