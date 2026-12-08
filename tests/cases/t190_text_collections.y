result::Status main() {
    using auto fruit=list(["苹果", "梨"])?;
    using auto colors=dict([pair("梨", "青"), pair("梨", "黄"), pair("苹果", "红")])?;
    println(len(fruit));
    println(len(colors));

    {
        using auto detail=text::concat("葡", "萄")?;
        fruit.append(detail.view())?;
        colors.set("葡萄", detail.view())?;
    }
    using auto saved=fruit.get(-1)?;
    using auto saved_color=colors.get("葡萄")?;
    fruit.set(-1, "香蕉")?;
    colors.set("葡萄", "紫")?;
    using auto popped=fruit.pop()?;
    fruit.clear();
    println(saved.view());
    println(saved_color.value_or("未知"));
    println(popped.view());
    println(len(fruit));
    auto empty=fruit.get(-1);
    println(empty.is_ok());

    {
        using auto detail=text::concat("编号", "")?;
        for(auto index in range(28)) {
            using auto key=text::format("key-{}", index)?;
            colors.set(key.view(), detail.view())?;
        }
    }
    using auto rehashed=colors.get("key-27")?;
    println(rehashed.value_or("未知"));
    println(colors.remove("葡萄"));
    println(colors.remove("葡萄"));
    using auto missing=colors.get("葡萄")?;
    println(missing.value_or("缺失"));
    colors.set("空", "")?;
    using auto present=colors.get("空")?;
    println(present.is_some());
    println(len(present.value_or("未知")));
    colors.clear();
    println(len(colors));
    println(rehashed.value_or("失效"));

    using auto numbers=dict([pair("普通字面量", 6)])?;
    println(numbers.get("普通字面量").value_or(0));
    return result::success();
}
