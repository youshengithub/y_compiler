T combine<T:numeric,U:numeric>(T left,U right){return left+right;}
int cells<R:int,T,C:int>(const ref T values[R][C]){return R*C;}
auto addDefault<T:numeric,U:numeric>(T left,U right=2.25){return left+right;}
auto mixed<T:numeric>(T first,auto second=0.5){return first+second;}

class Pair<T,U> {
    T first;U second;
    void init(T left,U right){first=left;second=right;}
};
class Calculator {
    T combine<T:numeric,U:numeric>(T left,U right) const {return left+right;}
    auto defaults<T,U>(T left,U right=3.5) const {return left+right;}
    auto borrow<T>(T left,const ref auto right) const {return left+right;}
};
namespace math {
    auto average<T:numeric,U:numeric>(T first,U second){return (first+second)/2;}
}

outnum(combine<real>(2,3));out(32);
real matrix[2][3]=[[1,2,3],[4.5,5,6]];outnum(cells<2>(matrix));out(32);
outnum(addDefault<int>(2));out(32);
auto pair=Pair<real>(3,2.75);outnum(pair.first);out(32);outnum(pair.second);out(32);
Calculator calc;outnum(calc.combine<real>(3,1.25));out(32);
outnum(Calculator().defaults<int>(4));out(32);
outnum(math::average<real>(3,10));out(32);
outnum(mixed<real>(3));out(32);outnum(mixed(3,4.25));out(32);
real sample=1.75;outnum(calc.borrow<int>(3,sample));
