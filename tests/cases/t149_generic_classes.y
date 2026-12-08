namespace collections{
    class Pair<T,U>{
        T first;
        U second;
        T left(){return first;}
        U right(){return second;}
        Pair<T,U> copied(){return this;}
    };

    class Box<T>{
        T value;
        auto get(){return value;}
    };

    Pair<int,real>[2] samples(){
        Pair<int,real> values[2];
        values[1].first=4;
        values[1].second=2.5;
        return values;
    }
}

auto copied=collections::samples()[1].copied();
outnum(copied.left());out(32);outnum(copied.right());
collections::Pair<collections::Pair<int,real>,int> nested;
nested.first=copied;
nested.second=10;
out(32);outnum(nested.first.right());out(32);outnum(nested.right());

collections::Box<collections::Pair<int,real>> box;
box.value=copied;
out(32);outnum(box.get().right());
