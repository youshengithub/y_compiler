using Temperature=real;
using Reading=Records::Entry<Temperature, (1+2)>;
using SameReading=Reading;
namespace Records {
    class Entry<T,N:int> {
        T temperature;
        int units[N];
        void init(T first){temperature=first;units[0]=7;}
        int count() const {return N;}
    };
    using Flag=bool;
    using DefaultReading=Entry<real,3>;
    using Vector<U,K:int>=Entry<U,K>;
    Flag positive(DefaultReading reading){return reading.temperature>0;}
}
using Fixed<T>=Records::Vector<T,(1+2)>;
using Narrow<T>=Records::Vector<T,0x3>;
using Scalar<T>=T;
Temperature inferred<T,N:int>(Records::Entry<Temperature,N> entry,T value){return entry.temperature+value;}
T fromAlias<T>(Fixed<T> entry){return entry.temperature;}
T fromHex<T>(Narrow<T> entry){return entry.temperature;}
Scalar<T> fromExpected<T>(){T result=3;return result;}
auto withDefault(SameReading reading,auto value=reading.temperature){return value;}
SameReading first=SameReading(2.5);
auto [reading,units]=first;
outnum(reading);out(32);outnum(units[0]);out(32);
outnum(first.count());out(32);outnum(Records::positive(first));out(32);
outnum(inferred(first,1.25));out(32);outnum(withDefault(Reading(4.25)));out(32);
outnum(fromAlias(Fixed<real>(5.25)));out(32);outnum(fromHex(first));out(32);
Scalar<real> selected=fromExpected();outnum(selected+.25);
