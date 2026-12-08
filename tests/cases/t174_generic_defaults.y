namespace Model {
    using Scalar=real;
    class Block<T,Width:int=4> {
        T data[Width];
        void init(T seed){data[0]=seed;}
        int count() const {return Width;}
    };
    using Sample<T,Width:int=(2+2)>=Block<T,Width>;
    class Factory<T> {
        U seed<U=T>() const {U value=3;return value;}
        U choose<U,V=U>(U first,V second=2){return first+second;}
    };
}

T initial<T:numeric=real>() {T value=2;return value;}
T fromArgument<T=real>(T value){return value;}
T fromShape<T>(Model::Sample<T> block){return block.data[0];}
T fromClass<T>(Model::Block<T> block){return block.data[0];}
int dependent<N:int,M:int=(N+2)>(){return M;}
T retAlias<T,U=Model::Block<T>>() {U block;return block.data[0];}
auto withRuntimeDefault<N:int=3>(auto value=N){return value;}

auto value=initial();
int expected=initial();
outnum(value+.25);out(32);outnum(expected);out(32);
outnum(fromArgument(3));out(32);
auto inferred=Model::Block(1.5);
Model::Block<real> explicit=Model::Block<real>(2.5);
Model::Sample<real> alias=Model::Sample<real>(4.5);
outnum(inferred.count());out(32);outnum(explicit.count());out(32);
outnum(fromShape(alias));out(32);outnum(fromClass(inferred));out(32);
outnum(dependent<5>());out(32);outnum(retAlias<real>());out(32);
Model::Factory<real> factory;
outnum(factory.seed()+.25);out(32);outnum(factory.choose<real>(2.5));out(32);
int fromMethod=factory.seed();outnum(fromMethod);out(32);
outnum(withRuntimeDefault());
