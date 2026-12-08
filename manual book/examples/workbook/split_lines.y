result::Status main() {
    let note="标题\r\n\r\n正文\u2028";
    using auto all=splitlines(note)?;
    println(all.size());
    for(auto line in all) { println("[" + line + "]"); }

    using auto reader=text::lines(note,keepends=true)?;
    while(reader.next()?) {
        println(len(reader.value()?));
    }
    return result::success();
}
