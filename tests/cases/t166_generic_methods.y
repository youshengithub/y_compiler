class Calc {
    private int bias;
    void init(auto n=2){bias=to_int(n);}
    private auto identity(auto value) const {return value;}
    auto sum(auto a,auto b=a+1) const {return this.identity(a)+b+bias;}
    auto readFirst(const auto values[]) const {return values[0];}
    void touch(ref auto value){value+=bias;}
    auto wrap(auto value) const {return value;}
    real fixed() const {return this.sum(1.25,2.5);}
};
class Sample {real value;void init(real x){value=x;}};
auto make(){return Calc(3);}
auto calc=Calc();outnum(calc.sum(4));out(32);outnum(calc.sum(1.5,2.25));out(32);
outnum(make().sum(5));out(32);outnum(calc.readFirst([2.75,4.5]));out(32);
real value=5.5;calc.touch(&value);outnum(value);out(32);
auto sample=Sample(8.25);outnum(calc.wrap(sample).value);
out(32);outnum(calc.fixed());
namespace sequence{
    class Offset<T>{
        T base;
        void init(T value){base=value;}
        auto adjust(auto input) const {return input+base;}
    };
}
out(32);outnum(sequence::Offset(.5).adjust(2));
