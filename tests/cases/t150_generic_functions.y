namespace calculations{
    T total<T:numeric>(T values[],T initial=0){
        T result=initial;
        for(auto value in values){result+=value;}
        return result;
    }
    T factorial<T:numeric>(T value){
        if(value<=1){return 1;}
        return value*factorial<T>(value-1);
    }
    auto first<T>(T values[]){return values[0];}
    T[2] twice<T>(T input){return [input,input];}
}
outnum(calculations::total<int>([1,2,3]));out(32);
outnum(calculations::total<real>([1,2.5,3],0.5));out(32);
outnum(calculations::factorial<int>(6));out(32);
outnum(calculations::first<real>(calculations::twice<real>(2.75)));out(32);
outnum(calculations::twice<int>(14)[1]);
