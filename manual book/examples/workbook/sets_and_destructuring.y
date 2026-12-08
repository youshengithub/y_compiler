result::Status main() {
    using auto names = set(["梨", "桃", "梨"])?;
    println(len(names));
    println("桃" in names);
    println(names.add("梨")?);
    println(names.remove("桃"));
    println("桃" in names);

    using auto entries = zip(["梨", "桃"], [4, 7])?;
    for (auto [name, count] in entries) {
        println(f"{name}:{count}");
    }
    return result::success();
}
