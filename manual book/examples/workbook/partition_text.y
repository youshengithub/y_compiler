import std.text as text;

result::Status main() {
    let message = u8"仓库:构建:通过";
    using auto first = text::partition(message, ":")?;
    using auto last = text::rpartition(message, ":")?;
    println(f"[{first.before()}] [{first.separator()}] [{first.after()}]");
    println(f"[{last.before()}] [{last.separator()}] [{last.after()}]");
    println(text::rfind(message, ":").value_or(-1));

    using auto missing = text::rpartition(message, "#")?;
    println(f"[{missing.before()}] [{missing.separator()}] [{missing.after()}]");
    return result::success();
}
