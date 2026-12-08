#include <stdio.y>

class Reading {
    int value;
    int history[2];

    auto current(){
        return this.value;
    }
};

Reading original;
original.value=42;
original.history[0]=7;

auto copy=original;
auto history=copy.history;
auto message="自动推导";
auto readings=[copy.current(),history[0]];
readings=[readings[1],readings[0]];
auto result=0;
for(auto reading in readings){
    result+=reading;
}

original.value=0;
original.history[0]=0;
print_str(message,4);out(32);outnum(result);out(10);
