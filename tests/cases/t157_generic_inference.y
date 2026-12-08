namespace toolbox{
    class Cell<T>{
        T item;
        void init(T value){item=value;}
    };
    T identity<T>(T value){return value;}
    T first<T>(T values[]){return values[0];}
    T read<T>(Cell<T> cell){return cell.item;}
    T repeat<T:numeric>(T value){
        if(value<=0){return 0;}
        return value+repeat(value-1);
    }
    T get<T>(ref T value){return value;}
    T add<T:numeric>(T left,T right=1){return left+right;}
}
auto pending(){return toolbox::identity(later());}
auto later(){return 2.5;}
outnum(pending());out(32);
outnum(toolbox::identity(3));out(32);
outnum(toolbox::identity(toolbox::identity(5)));out(32);
outnum(toolbox::first([2.75,4.5]));out(32);
int values[3]=[4,8,12];
outnum(toolbox::first(slice(values,1,2)));out(32);
auto cell=toolbox::Cell<int>(42);
outnum(toolbox::read(cell));out(32);
outnum(toolbox::repeat(5));out(32);
outnum(toolbox::get(&values[2]));out(32);
outnum(toolbox::add(7));out(32);
outnum(toolbox::identity(true));

class Holder<T>{T item;void init(T value){item=value;}};
Holder<T> hold<T>(T value){return Holder<T>(value);}
out(32);outnum(hold(13).item);out(32);outnum(hold<int>(17).item);
