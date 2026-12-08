result::Status main() {
    using auto items=list(["梨","桃","梨"])?;
    println(items.count("梨"));
    println(items.index("梨",start=1).value_or(-1));
    using auto original=items.reversed()?;
    println(items.remove("梨")?);
    items.reverse()?;
    using auto current=items.join(" / ")?;
    using auto saved=original.join(" / ")?;
    println(current.view());
    println(saved.view());
    return result::success();
}
