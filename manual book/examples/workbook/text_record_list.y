data class User {
    text name;
    int score;
    text group;
};

result::Status main() {
    auto people=list<User>();
    people.append(User("小林",8,"北"))?;
    {
        using auto name=f"小{42}";
        using auto group=f"第{2}组";
        people.append(User(name.view(),10,group.view()))?;
    }
    println(len(people));
    auto user=people[-1];
    auto copy=people[1:];
    people[-1]=User("新成员",12,"南");
    for(auto index, replacement in people[1:]) {
        println(f"{index}: {replacement.name}");
    }
    for(auto original in copy) {
        copy.clear();
        println(original);
    }
    people.clear();
    println(user);
    auto updated=[User(item.name,item.score+1,item.group)
                  for item in [user] if item.score>=10];
    for(auto item in updated) { println(item); }
    using auto orders=zip(["梨","桃"],[4,7])?;
    for(auto order in orders) {
        println(f"{order.first}: {order.second}");
    }
    return result::success();
}
