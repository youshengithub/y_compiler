extern callback transform(i32) returns i32;
extern c i32 apply_twice(transform callback,i32 value);

int increment(int value){
    return value+1;
}

outnum(apply_twice(&increment,10));out(10);
