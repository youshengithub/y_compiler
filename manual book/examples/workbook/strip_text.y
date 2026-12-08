result::Status main() {
    let raw=" \u3000梨\u3000 ";
    using auto left=text::lstrip(raw)?;
    using auto both=text::strip(raw)?;
    println("[" + left.view() + "]");
    println("[" + both.view() + "]");

    using auto noted=text::strip(",,  说明 ,",characters=", ")?;
    using auto prefix=text::removeprefix("------记录", "---")?;
    using auto filename=text::removesuffix("报告.txt", ".txt")?;
    println(noted.view());
    println(prefix.view());
    println(filename.view());
    return result::success();
}
