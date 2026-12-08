class User {
    int id;
    int grade;
    void init(int number,int rank) { id=number; grade=rank; }
};

int calls=0;

auto make_rows() {
    calls++;
    return [[10,20],[30,40]];
}

result::Status main() {
    auto matrix=[[1,2],[3,4],[5,6]];
    auto a=70;
    auto total=0;
    for (auto [a,b] in matrix) {
        if(a==3) { continue; }
        total+=a+b;
        a=99;
    }
    println(total);
    println(a);
    println(matrix[0][0]);

    for (auto [first,second] in make_rows()) {
        println(first+second);
        break;
    }
    println(calls);

    for (auto [_,grade] in [User(1,8),User(2,9)]) { println(grade); }
    for (auto [name,value] in zip(["梨","桃","杏"],[4,5])?) {
        println(f"{name}/{value}");
    }
    auto grades={"梨":91,"桃":93};
    for (auto [name,value] in grades.items()?) {
        println(f"{name}/{value}");
    }
    for (auto [_,_] in (matrix)) {}
    for (auto [_,_] in matrix) { break; }
    return result::success();
}
