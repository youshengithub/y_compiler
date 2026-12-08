result::Status main() {
    let name = "梨";
    println(3 * name);
    println(len(name * 0));

    using auto words = split("  甲\t乙　丙  ")?;
    using auto label = words.join("/")?;
    println(label.view());

    using auto first_split = split("  甲  乙 丙  ", maxsplit=1)?;
    for (auto field in first_split) {
        println("[" + field + "]");
    }
    using auto columns = split("梨::桃:", ":", maxsplit=1)?;
    using auto row = columns.join("/")?;
    println(row.view());
    return result::success();
}
