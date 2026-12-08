result::Status main() {
    using auto fruit = list(["苹果", "梨"])?;
    using auto cities = dict([pair("四川", "成都")])?;

    using auto last = fruit.get(-1)?;
    using auto city = cities.get("四川")?;
    fruit.clear();
    cities.set("四川", "绵阳")?;
    println(last.view());
    println(city.value_or("未知"));

    using auto fields = split("苹果,梨,桃", ",")?;
    using auto label = fields.join(" / ")?;
    println(label.view());
    for (auto index, auto field in split("左,右", ",")?) {
        io::print_format("{} {}\n", index, field)?;
    }
    return result::success();
}
