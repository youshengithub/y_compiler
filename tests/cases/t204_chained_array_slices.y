int calls;
int steps(int marker,int value) { calls=calls*10+marker; return value; }

class Box {
    int data;
    void init(int value) { data=value; }
    int peek() const { return data; }
};

int first(const int values[]) {
    return values[1:][0];
}

result::Status main() {
    auto items=[10,20,30,40,50];
    println(items[steps(1,1):steps(2,5)][steps(3,2)]);
    println(calls);
    println(items[1:][1:][0]);
    println((items)[0]);
    println(first(items[1:]));
    auto mutable_range=(items[1:])[1:3];
    mutable_range[0]=77;
    println(items[2]);
    real numbers[3]=[2.5,3.75,4.25];
    println(numbers[1:][1]);
    auto boxes=[Box(5),Box(9)];
    auto box=boxes[1:][0]; println(box.peek());
    text word="夕🍐山野";
    println(word[1:][0]);
    println(word[1:][1]);
    println(len(items[100:][0:0]));
    return result::success();
}
