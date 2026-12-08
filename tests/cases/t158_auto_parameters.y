class Point{int x;void init(int value){x=value;}};
namespace choose{
    auto add(auto left,auto right){return left+right;}
    auto first(auto values[]){return values[0];}
    auto held(ref auto value){return value;}
    auto defaulted(auto value=3){return value;}
    int size(auto entries[]){return len(entries);}
}
auto saved=choose::add(2,4.5);
Point location=Point(42);
outnum(saved);out(32);
outnum(choose::first([Point(9),location]).x);out(32);
outnum(choose::held(&location).x);out(32);
outnum(choose::defaulted<real>());out(32);
outnum(choose::size([true,false]));out(32);
outnum(choose::add(3,4));
