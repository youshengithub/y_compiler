data class User {
    text name;
    int score;
    text group;
};

class Nested {
    User user;
    text tags[2];
};

result::Status main() {
    using auto people=list([User("林",8,"北"),User("周",9,"西")])?;
    {
        using auto label=f"组{3}";
        people[0]=User(label.view(),10,label.view());
    }
    auto saved=people[0];
    auto filtered=[User(user.name,user.score+1,user.group) for user in people if user.score>9];
    for(auto index, user in people) {
        people[index]=User("更换",11,"南");
        println(user);
        if(index==0) { continue; }
        break;
    }
    people.clear();
    println(saved);
    for(auto user in filtered[:]) { println(user); }
    try {
        auto missing=people[-1];
        println(missing);
    } catch(result::Error error) {
        println(error.message);
    }
    using auto nested=collections::TextRecordList<Nested>();
    {
        using auto tag=f"第{42}项";
        Nested row;
        row.user=saved;
        row.tags[0]=tag.view();
        row.tags[1]="固定";
        nested.append(row)?;
    }
    auto row=nested[0];
    nested.clear();
    println(row.user.name);
    println(row.tags[0]);
    println(row.tags[1]);
    using auto zipped=zip(["梨","桃"],[4])?;
    for(auto entry in zipped) { println(f"{entry.first}/{entry.second}"); }
    auto numbers=list();
    numbers.append(42)?;
    println(numbers[0]);
    using auto names=list<text>();
    names.append("林")?;
    for(auto name in names) { println(name); }
    auto empty=list<User>();
    println(len(empty));
    using auto texts=collections::TextRecordList<text>();
    using auto dynamic=f"编号{3}";
    texts.append(dynamic.view())?;
    for(auto text_value in texts) {
        texts.clear();
        println(text_value);
    }
    auto counts=dict();
    counts["梨"]=4;
    println(counts["梨"]);
    using auto labels=dict<text>();
    labels["名称"]="桃";
    auto label=labels["名称"];
    println(label.view());
    return result::success();
}
