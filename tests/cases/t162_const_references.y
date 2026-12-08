class Gauge {
    private real stored;
    void init(real reading){stored=reading;}
    real value() const {return stored;}
    void set(real reading){stored=reading;}
};
real inspect(const ref Gauge gauge){return gauge.value();}
int diagonal(const ref int data[2][2]){return data[0][0]+data[1][1];}
bool flag(const ref bool value){return value;}
auto scalar(const ref auto item){return item;}
void demonstrate(const Gauge readings[],const ref int matrix[2][2]){
    const ref auto second=readings[1];
    outnum(inspect(second));out(32);outnum(inspect(&readings[0]));out(32);
    const ref int alias[2][2]=matrix;
    outnum(diagonal(alias));out(32);
    bool enabled=true;outnum(flag(enabled));out(32);outnum(scalar(matrix[0][1]));out(32);
}
auto readings=[Gauge(2.25),Gauge(3.75)];
int matrix[2][2]=[[5,7],[11,13]];
demonstrate(readings,matrix);
readings[1].set(8.5);outnum(inspect(readings[1]));
