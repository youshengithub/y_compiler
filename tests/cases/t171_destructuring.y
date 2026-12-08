int calls=0;
class Entry {
    real temperature;
    bool enabled;
    int counts[2];
};
auto sample(){
    calls++;
    Entry entry;
    entry.temperature=3.25;
    entry.enabled=true;
    entry.counts[0]=4;entry.counts[1]=9;
    return entry;
}
auto unpackForward(){
    auto [temperature,enabled,counts]=later();
    return temperature+counts[0]+enabled;
}
auto later(){return sample();}
auto [temperature,enabled,counts]=sample();
outnum(temperature);out(32);outnum(!enabled);out(32);outnum(counts[1]);out(32);
auto [first,second]=[[1,2],[3,4]];
first[1]=6;outnum(first[1]+second[0]);out(32);
auto [a,b]=[2.5,3.25];outnum(a+b);out(32);
outnum(unpackForward());out(32);outnum(calls);
auto [selected,_,_]=sample();
auto [_,_,_]=sample();
class Credential{private int secret;real reading;};
Credential info;info.reading=4.5;
auto [_,reading]=info;
out(32);outnum(selected+reading);out(32);outnum(calls);
