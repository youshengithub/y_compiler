class Packet<T> {T value;void init(T item){value=item;}};
class Router {
    private T identity<T>(T value) const {return value;}
    T get<T>(T value) const {return this.identity<T>(value);}
    U scale<U:numeric>(U value=2) const {return value*2;}
    int select(int value) const {return value+1;}
    T select<T>(T value) const {return value;}
    int[N] indices<N:int>() const {
        int result[N];
        for(int i=0;i<N;i++){result[i]=i+1;}
        return result;
    }
    int length<V,N:int>(const ref V values[N]) const {return N;}
    Packet<U> packet<U>(U value) const {return Packet<U>(value);}
};
namespace shapes {
    class Item<T> {T value;void init(T item){value=item;}};
    class Offset<T,N:int> {
        T base;
        void init<U:numeric>(T value,U delta){base=value+delta;}
        Item<U> adjust<U:numeric>(U value) const {return Item<U>(value+N);}
        auto first<U>(Item<U> item) const {return item.value+base;}
        auto keep(auto value) const {Item<T> saved=Item<T>(base);return saved.value+value;}
    };
}
Router router;
outnum(router.get(4));out(32);outnum(router.get<real>(3));out(32);
outnum(Router().scale<real>());out(32);outnum(router.indices<3>()[2]);out(32);
real values[2]=[1.25,2.5];outnum(router.length(values));out(32);
auto base=shapes::Offset<real,3>(.5,2);
outnum(base.adjust<real>(.25).value);out(32);
outnum(base.first(shapes::Item(1)));out(32);
outnum(base.keep(.5));out(32);
outnum(router.get<shapes::Item<int>>(shapes::Item(8)).value);out(32);
outnum(router.select(4));out(32);outnum(router.select<real>(4));out(32);
outnum(router.packet(9).value);out(32);
Packet<int> last=Packet<int>(10);outnum(last.value);
