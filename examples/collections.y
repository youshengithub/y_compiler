#include <algorithm.y>
#include <stdio.y>

IntVector values;
values.init();
values.push(4);
values.push(-2);
values.push(4);
values.push(7);
values.sort();

int index;
int result[1];
for(index=0;index<values.length();index++){
    if(values.at(index,result)==1){
        println_int(result[0]);
    }
}
println_int(values.find_sorted(4));
