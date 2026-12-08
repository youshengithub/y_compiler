int amount=100;
namespace counts{
    int amount=3;
    int values[4]=[4,5,6,7];
    auto view=slice(values,1,2);
    int bump(){amount+=2;return amount;}
    int local(){int amount=80;return amount;}
    namespace inner{
        int get(){return amount+1;}
    }
    class Counter{
        int value=2;
        int bump(){value++;return value;}
    };
    Counter first;
    Counter rows[2];
}
outnum(counts::bump());out(32);
outnum(counts::inner::get());out(32);
outnum(counts::local());out(32);
outnum(amount);out(32);
outnum(counts::first.bump());out(32);
outnum(counts::rows[1].bump());out(32);
counts::view[1]=42;
outnum(counts::values[2]);
