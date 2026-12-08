int count(const int values[]) {
    return len(values);
}

result::Status main() {
    println(count([]));
    println(sum([]));
    println(any([]));
    println(all([]));

    auto groups = {"甲": [], "乙": [7]};
    auto first = groups["甲"];
    auto second = groups["乙"];
    println(len(first));
    println(second.sum());

    groups["乙"] = [];
    auto cleared = groups["乙"];
    println(len(cleared));

    auto decimals = sorted<real>([])?;
    decimals.append(0.25)?;
    println(decimals.sum());
    return result::success();
}
