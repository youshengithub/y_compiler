int defaultCalls=0;
real basis(){defaultCalls++;return 2.75;}

T choose<T:numeric>(T value=basis(),int extra=2){return value+extra;}

class Reader {
    auto amount(auto value=basis()) const {return value;}
};

outnum(choose<int>(5,9));out(32);
outnum(choose<int>(5));out(32);
outnum(choose<real>());out(32);
Reader reader;
outnum(reader.amount(6));out(32);
outnum(reader.amount());out(32);
outnum(defaultCalls);
