namespace samples{
    class Box<T>{
        private T value;
        void init(T item){value=item;}
        T read() const {return value;}
    };
}
class Pair<T,U>{T first;U second;void init(T x,U y){first=x;second=y;}};
class Mirror<T>{T item;void init(samples::Box<T> box){item=box.read();}};
class Numeric<T:numeric>{T item;void init(T value){item=value;}};
auto delayed(){return samples::Box(later());}
auto later(){return 7.25;}
auto pair=Pair(3,true);outnum(pair.first);out(32);outnum(!pair.second);out(32);
auto boxed=samples::Box(1.5);outnum(boxed.read());out(32);
outnum(Mirror(boxed).item);out(32);outnum(delayed().read());out(32);
outnum(Numeric(5).item);out(32);
samples::Box<real> explicit_later=samples::Box<real>(6.5);
outnum(explicit_later.read());
