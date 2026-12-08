int calls=0;
int start(){calls++;return 1;}
int weighted(const int values[]){
    int total=0;
    for(auto index,auto value in values){total+=index*value;}
    return total;
}
auto values=[5,6,7,8];
int index=99;
for(auto index,ref value in (slice(values,start(),3))){
    if(index==1){continue;}
    value+=index;
}
outnum(values[1]);out(32);outnum(values[2]);out(32);outnum(values[3]);out(32);
outnum(weighted(values));out(32);outnum(index);out(32);outnum(calls);out(32);
int matrix[2][2]=[[1,2],[3,4]];
for(auto row_index,ref row in matrix){row[1]+=row_index;}
outnum(matrix[1][1]);out(32);
int empty=0;
for(auto offset,auto item in slice(values,len(values),0)){empty+=offset+item;}
outnum(empty);
