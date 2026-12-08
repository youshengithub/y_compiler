import std.json as json;

result::Result<int> main() {
    using auto document=json::parse("{\"name\":\"山梨\\u00b7果园\",\"active\":true}")?;
    let root=document.root()?;
    let value=root.get("name")?;
    using auto title=value.as_text()?;
    println(title.view());
    return result::ok(0);
}
