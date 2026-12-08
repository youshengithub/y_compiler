class Fixed<T,N:int>{
    T items[N];
    void init(const ref T source[N]){
        for(int i=0;i<N;i++){items[i]=source[i];}
    }
    int size() const {return N;}
    T last() const {return items[N-1];}
};
class Repeat<T,N:int>{
    T values[N];
    int count() const {return len(values);}
};
int width<T,N:int>(const ref T values[N]){return N;}
int cells<R:int,C:int>(const ref int values[R][C]){return R*C;}
T tail<T,N:int>(Fixed<T,N> box){return box.last();}
int shift<Amount:int>(int value){return value+Amount;}
const int CAPACITY=2+2;
real items[CAPACITY]=[1,2.5,3,4.25];
auto sequence=Fixed(items);
outnum(sequence.size());out(32);outnum(sequence.last());out(32);
outnum(width(items));out(32);outnum(tail(sequence));out(32);
int matrix[2][3]=[[1,2,3],[4,5,6]];outnum(cells(matrix));out(32);
outnum(shift<-0x3>(10));out(32);outnum(Repeat<int,0x4>().count());
int[N] indices<N:int>(){
    int result[N];
    for(int i=0;i<N;i++){result[i]=i+1;}
    return result;
}
out(32);outnum(indices<3>()[2]);
int match<Code:int>(int value){switch(value){case Code:return 1;default:return 0;}}
out(32);outnum(match<5>(5));
class Counter {
    int read<N:int>() const {return N;}
    int next<N:int>() const {return this.read<(N+1)>();}
};
int sum<A:int,B:int>(){return A+B;}
out(32);outnum(Counter().next<(2+2)>());
out(32);outnum(Repeat<int,((1+2)*2)>().count());
out(32);outnum(sum<(4>1),(2+(7%3))>());
