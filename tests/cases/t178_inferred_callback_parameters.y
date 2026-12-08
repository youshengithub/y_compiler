int twice(int value){return value*2;}
int plusThree(int value){return value+3;}
real half(real value){return value/2.0;}
auto apply(auto function, auto value){return function(value);}
auto defaultApply(auto function = &twice, auto value = 7){return function(value);}
auto forwardCall(auto function, auto value){return apply(function,value);}
auto identity(auto function){return function;}
auto pick(bool useTwice){if(useTwice){return &twice;}return &plusThree;}
auto invokeWith<T>(auto function, T value){return function(value);}
class Invoker{
    auto apply(auto function,auto value) const {return function(value);}
    auto useDefault(auto function=&half,auto value=5.0) const {return function(value);}
};
auto invoker=Invoker();
auto stored=identity(pick(false));
outnum(apply(&twice,4));out(32);
outnum(apply(&half,7.0));out(32);
outnum(defaultApply());out(32);
outnum(defaultApply(&half,9.0));out(32);
outnum(forwardCall(pick(true),5));out(32);
outnum(stored(4));out(32);
outnum(invokeWith<real>(&half,3.0));out(32);
outnum(invoker.apply(&plusThree,9));out(32);
outnum(invoker.useDefault());out(32);

int written=0;
int callOrder=0;
int update(int value=4){callOrder=callOrder*10+3;return value+2;}
auto create(){callOrder=callOrder*10+1;return &update;}
int argument(){callOrder=callOrder*10+2;return 7;}
auto factory(){return &create;}
outnum(factory()()(argument()));out(32);
outnum(callOrder);out(32);
outnum(pick(false)(4));out(32);
class CallbackFactory{auto get() const{return &half;}};
outnum(CallbackFactory().get()(7.0));out(32);
void save(int value){written=value;}
auto setter(){return &save;}
setter()(33);outnum(written);
