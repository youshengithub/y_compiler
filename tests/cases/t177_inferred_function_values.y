namespace Steps {
    int increase(int n, int amount=2) { return n+amount; }
    int scale(int n, int amount) { return n*amount; }
}

T select<T:numeric>(T value, T other) { return value; }
auto fractional(real value) { return value+0.75; }

auto calculate=&Steps::increase;
int change() { calculate=&Steps::scale; return 3; }

outnum(calculate(change(),4));out(32);
outnum(calculate(3,4));out(32);
auto copy=calculate;
calculate=&Steps::increase;
outnum(copy(3,4));out(32);
outnum(calculate(3,4));out(32);
auto choose=&select<int>;
outnum(choose(8,9));out(32);
auto convert=&fractional;
outnum(convert(2));out(32);
int choose_scale=1;
auto selected=(choose_scale!=0)?&Steps::scale:&Steps::increase;
outnum(selected(3,4));

auto operation(bool multiply) {if(multiply){return &Steps::scale;}return &Steps::increase;}
auto deferred(){auto functionValue=makeFractional();return functionValue(3.5);}
auto makeFractional(){return &fractional;}
class Factory {auto callback() const {return &fractional;}};
auto returnFactory(){return &makeFractional;}
auto operationCopy=operation(true);
out(32);outnum(deferred());out(32);outnum(operationCopy(6,2));
operationCopy=operation(false);
out(32);outnum(operationCopy(6,2));
auto methodResult=Factory().callback();
out(32);outnum(methodResult(0.5));
auto nestedFactory=returnFactory();auto nestedResult=nestedFactory();
out(32);outnum(nestedResult(1.75));
