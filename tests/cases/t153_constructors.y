int order=0;
int field(){order=order*10+2;return order;}
int argument(){order=order*10+1;return order;}
namespace geometry{
    class Point{
        real x=1.5;
        real y=2.0;
        void init(real first,real second=4.5){x+=first;y+=second;}
        real total(){return x+y;}
    };
}
class Sample{
    int code=field();
    void init(int value){order=order*10+3;code+=value;}
};
class Plain{int value=9;};
class Box<T>{
    T value;
    void init(T first){value=first;}
    T get(){return value;}
};
auto sample=Sample(argument());
outnum(order);out(32);outnum(sample.code);out(32);
outnum(geometry::Point(2).total());out(32);
geometry::Point a=geometry::Point(1,2.5);
auto choices=[geometry::Point(0,1),geometry::Point(3,4)];
outnum(a.total());out(32);outnum(choices[1].total());out(32);
outnum(Plain().value);out(32);
outnum(Box<real>(4).get());out(32);
auto make(){return Box<int>(12);}
outnum(make().get());

void change(ref geometry::Point point){point.x=8.5;}
int index=1;
change(&choices[index]);
int address=&a;
change(address);
out(32);outnum(a.x);out(32);outnum(choices[1].x);
