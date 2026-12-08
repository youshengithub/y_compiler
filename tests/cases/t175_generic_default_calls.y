int calls=0;
T wrap<T>(T value){calls++;return value;}
auto first(auto value=wrap(1.25)){return value;}
auto forwardDefault(auto value=forwarded(2.5)){return value;}
auto forwarded(auto value){calls++;return value+.25;}
namespace Samples {
    real basis=3.5;
    T scale<T:numeric>(T value){return value*2;}
    auto example(auto value=scale(basis)){return value;}
}
class Device {
    real baseline;
    T echo<T>(T value) const {return value;}
    auto read(auto amount=this.echo(baseline)) const {return amount;}
};

outnum(first());out(32);outnum(first(8.0));out(32);
outnum(forwardDefault());out(32);outnum(Samples::example());out(32);
Device device;device.baseline=4.75;
outnum(device.read());out(32);outnum(calls);
