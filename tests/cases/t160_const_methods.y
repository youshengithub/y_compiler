class Sample<T:numeric>{
    private T value;
    void init(T reading){value=reading;}
    T read() const {return this.value;}
    T twice() const {return this.read()+value;}
};
real combined(const Sample<real> readings[]){
    auto copy=slice(readings,0,2);
    return copy[0].twice()+slice(copy,1,1)[0].read();
}
auto data=[Sample<real>(1.5),Sample<real>(4.25)];
outnum(combined(data));out(32);outnum(data[1].twice());
