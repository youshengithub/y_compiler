class User {
    int id;
    void init(int number) { id = number; }
};

result::Status main() {
    using auto scores = list([8, 2, 6])?;
    auto last_two = scores[1:];
    using auto ordered = sorted(scores)?;
    println(f"排序后首项 {ordered[0]}");

    auto groups = {"甲": [4, 9], "乙": [5]};
    auto first_group = groups["甲"];
    if ("乙" in groups) {
        println(f"甲组合计 {first_group.sum()}");
    }

    using auto people = list([User(12), User(32)])?;
    auto last = people[-1];
    println(f"最后一位编号 {last.id}");

    for (auto row in zip(last_two, first_group)?) {
        println(f"{row.first} 对应 {row.second}");
    }
    return result::success();
}
