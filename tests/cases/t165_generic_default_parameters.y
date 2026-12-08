T keep<T>(T value=2){return value;}
auto pair_sum(auto left=4,auto right=left+2.25){return left+right;}
auto enable(auto flag=true){return !flag;}
class Box<T>{
    T item;
    void init(T value=3+4){item=value;}
};
class Pair<T,U>{
    T left; U right;
    void init(T a,U b=a+2.5){left=a;right=b;}
};
outnum(keep());out(32);outnum(keep(7.75));out(32);outnum(keep<real>(9));out(32);
outnum(pair_sum());out(32);outnum(pair_sum(1.25));out(32);outnum(pair_sum(3,4.5));out(32);
outnum(enable());out(32);outnum(enable(false));out(32);outnum(Box().item);out(32);
outnum(Pair(5).right);out(32);

int visits=0;
real seed=80.5;
namespace settings {
    int seed=3;
    auto take(auto value=seed,auto extra=make(value)+0.5){return value+extra;}
    auto make(int seed){visits++;return seed+0.25;}
    class Config {
        real base=1.25;
        auto read(auto value=this.base) const {return value;}
    };
}
real fromCaller(){int seed=91;return settings::take();}
auto config=settings::Config();
outnum(settings::take(2,1.0));out(32);outnum(visits);out(32);
outnum(fromCaller());out(32);outnum(visits);out(32);outnum(config.read());out(32);
auto laterResult(){return keepFromSource();}
auto keepFromSource(auto value=nextValue()){return value;}
auto nextValue(){return .625;}
outnum(laterResult());out(32);

class Reading {real temperature;void init(real value){temperature=value;}};
auto fromField<T>(T reading,auto value=reading.temperature){return value;}
auto fromCount<T,N:int>(const ref T values[N],auto value=N+values[0]){return value;}
auto fromSlice(const real values[],auto count=len(values)){return count;}
class Window<N:int>{
    auto width(auto span=N/2.0) const {return span;}
};
outnum(fromField(Reading(7.25)));out(32);
real measurements[3]=[1.5,2.75,3.25];outnum(fromCount(measurements));out(32);
outnum(fromSlice(slice(measurements,1,2)));out(32);
outnum(Window<5>().width());
