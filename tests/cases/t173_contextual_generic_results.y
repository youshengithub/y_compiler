T initial<T>() {T item=2;return item;}
T[N] padded<T,N:int>() {T result[N];result[N-1]=4;return result;}
T echo<T>(T value){return value;}
class Factory {
    T issue<T>() const {T result=3;return result;}
    real doubleValue(real value) const {return value*2;}
};
class Box<T>{T value;};
class Gauge{real value;void init(real value){this.value=value;}};
real increment(real value){return value+0.5;}
real fromReturn(){return initial();}
real[2] fromArrayReturn(){return padded();}

real first=initial();int second=initial();
real row[3]=padded();real alternative[2]=fromArrayReturn();
Factory f;real third=f.issue();real fourth=Factory().issue();
real assigned;assigned=initial();
Box<real> empty=Box();real promoted=echo(7);
outnum(first+.25);out(32);outnum(second);out(32);outnum(row[2]);out(32);
outnum(alternative[1]);out(32);outnum(third+fourth);out(32);outnum(assigned);out(32);
outnum(fromReturn());out(32);outnum(empty.value);out(32);outnum(promoted+.5);out(32);
auto selected=increment(initial());outnum(selected);out(32);
outnum(Factory().doubleValue(initial()));out(32);outnum(Gauge(initial()).value);

int evaluations=0;
T counted<T>() {evaluations+=1;T value=3;return value;}
T add<T>(T first,T second=2.5) {return first+second;}
real[2] fromEntries(){return [counted(),2.5];}
Box<T> fresh<T>() {Box<T> value;value.value=3;return value;}
T combine<T>(Box<T> item,T extra) {return item.value+extra;}

real nested=echo(echo(initial()));
auto inferred=add(counted(),4.5);
auto defaulted=add(counted());
real chosen=(1)?counted():counted();
real values[2]=[counted(),4.5];
values=[counted(),5.5];
auto returned=fromEntries();
real packed=combine(fresh(),2.5);
out(32);outnum(nested+.25);out(32);outnum(inferred);out(32);outnum(defaulted);
out(32);outnum(chosen);out(32);outnum(values[1]);out(32);outnum(returned[0]);
out(32);outnum(packed);out(32);outnum(evaluations);
