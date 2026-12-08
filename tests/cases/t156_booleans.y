bool normalize(bool value=-2){return value;}
bool from_real(real value){return value;}
auto delayed(){return !enable();}
auto enable(){return true;}
bool any(bool values[]){
    for(auto value in values){if(value){return true;}}
    return false;
}
bool[3] flags(){return [1,-0.0,2.5];}
class Lamp<T>{
    T enabled;
    void init(T initial){enabled=initial;}
    T read(){return enabled;}
};
void update(ref bool target){target=-7.0;}

auto on=true;
bool off=-0.0;
outnum(on);out(32);outnum(off);out(32);
outnum(normalize());out(32);outnum(normalize(0.0));out(32);
outnum(from_real(-0.0));out(32);outnum(from_real(real_from_bits(0x7ff8000000000000)));out(32);
outnum(delayed());out(32);outnum(!false);out(32);outnum(!2);out(32);
bool values[3]=flags();
outnum(values[0]);out(32);outnum(values[1]);out(32);
outnum(any(slice(values,1,2)));out(32);
outnum(any([0,0.0,false]));out(32);
update(&values[1]);outnum(values[1]);out(32);
outnum(Lamp<bool>(3).read());out(32);
outnum(true+true);

int called=0;
bool tick(){called++;return true;}
bool skipped=false && tick();
bool taken=true || tick();
out(32);outnum(skipped);out(32);outnum(taken);out(32);outnum(called);out(32);
switch(values[true]){
    case true:outnum(9);break;
    default:outnum(0);
}
