data class User {
    text name;
    int score;
};

result::Status main() {
    auto user = User("小林", 8);
    println(user);
    using auto counts = counter(["梨", "桃", "梨"])?;
    println(counts["梨"]);

    using auto groups = text_groups();
    groups.append("水果", "梨")?;
    groups.append("水果", "桃")?;
    auto fruit = groups["水果"];
    using auto label = fruit.join("/")?;
    println(label.view());

    using auto root = path("examples/workbook/fixtures")?;
    auto file = root / "python_lines.txt";
    using auto extension = file.suffix()?;
    println(extension.view());
    using auto matches = root.glob("python_*.txt")?;
    println(len(matches));
    return result::success();
}
