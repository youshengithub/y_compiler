result::Status main() {
    let source="examples/workbook/fixtures/local-note.txt";
    using auto file=path(source)?;
    using auto lines=file.read_lines()?;
    println(len(lines));
    for(auto line in lines) { println(line); }
    return result::success();
}
