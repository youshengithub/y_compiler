class User {
    int id;
    int level;
    void init(int number,int rank) { id=number; level=rank; }
};

result::Status main() {
    using auto people=list([User(12,1),User(32,5)])?;
    auto previous=people[-1];
    people[-1]=User(30,4);
    println(previous.id);
    for(auto person in people) { println(person.level); }

    auto departments={"产品":[1,2,3],"研发":[4]};
    auto product=departments["产品"];
    departments["产品"]=[9];
    println(product.sum());
    if("研发" in departments) { println(len(departments)); }
    auto updated=departments["产品"];
    println(updated[0]);

    for(auto entry in zip([9,8,7],[1.5,2.5])?) {
        println(f"{entry.first}/{entry.second}");
    }
    using auto other=list([20,30])?;
    for(auto row in zip(product,other)?) {
        println(f"{row.first}/{row.second}");
    }

    using auto unordered=list([5,1,4,1])?;
    using auto ordered=sorted(unordered)?;
    for(auto value in ordered) { println(value); }
    using auto reverse=sorted([2.5,1.5,3.5],reverse=true)?;
    println(reverse[0]);
    println(unordered[0]);
    return result::success();
}
