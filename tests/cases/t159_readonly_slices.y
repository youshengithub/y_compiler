int sum(const int values[]){
    int total=0;
    for(auto value in values){total+=value;}
    return total;
}
int middle(const int values[]){
    auto view=slice(values,1,len(values)-2);
    return sum(view);
}
class Sample{
    int reading;
    void init(int value){reading=value;}
    void set(int value){reading=value;}
};
int inspect(const Sample items[]){
    auto copy=items[0];
    copy.set(8);
    return items[0].reading+copy.reading;
}
auto first(const auto values[]){return values[0];}
int data[4]=[4,5,6,7];
auto values=[Sample(2),Sample(3)];
outnum(middle(data));out(32);
outnum(sum(slice(data,0,3)));out(32);
outnum(inspect(values));out(32);
outnum(values[0].reading);out(32);
outnum(first([2.5,3.5]));out(32);
outnum(first([true,false]));out(32);
int consume(const int view[]){return len(view);}
outnum(consume(slice(data,4,0)));
