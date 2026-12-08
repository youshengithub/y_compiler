int calls=0;
int next(){calls++;return 1;}
class Counter{
    int count=3;
    void add(int amount){count+=amount;}
};
Counter counters[2];
int data[2][3]=[[1,2,3],[4,5,6]];
real values[3]=[1.5,2.5,3.5];

int edit(ref int matrix[2][3]){
    ref auto row=matrix[next()];
    ref int item=row[1];
    item+=20;
    ref auto counter=counters[next()];
    counter.add(item);
    return len(row)+counter.count;
}

auto adjust(real numbers[]){
    ref real chosen=numbers[next()];
    chosen*=2;
    return chosen;
}

outnum(edit(&data));out(32);outnum(data[1][1]);out(32);
outnum(counters[1].count);out(32);outnum(adjust(values));out(32);
outnum(values[1]);out(32);outnum(calls);
