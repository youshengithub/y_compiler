int step(int value){return value+100;}
class Point{
    real x;
    real read(){return x;}
};
namespace second{
    class Point{
        real x=1.25;
        real read(){return x;}
        real previous(){
            Point copy;
            return copy.read();
        }
    };
}

outnum(first::step(2));out(32);
outnum(second::step(2));out(32);
outnum(step(5));out(32);
outnum(first::nested::call());out(32);
outnum(first::width());out(32);
outnum(first::array()[1]);out(32);
outnum(second::point().read());

namespace first{
    int width(){return len(6);}
    int step(int value, int bonus=10){return value+bonus;}
    auto array(){return [2,4,6];}
    namespace nested{
        auto call(){return step(3);}
    }
}

namespace first{
    int len(int value){return value+1;}
}

namespace second{
    int step(int value){return value+20;}
    auto point(){
        Point result;
        result.x=2.5;
        return result;
    }
    Point[2] points(){
        Point values[2];
        values[1].x=4.5;
        return values;
    }
    real inspect(Point item){return item.previous()+item.read();}
}

second::Point external=second::point();
out(32);outnum(second::inspect(external));
out(32);outnum(second::points()[1].read());
