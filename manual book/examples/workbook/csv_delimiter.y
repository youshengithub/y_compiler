import std.csv as csv;

result::Status main() {
    let path="examples/workbook/fixtures/semicolon.csv";
    using auto reader=csv::open(path, delimiter=";")?;
    using auto row=reader.read_row()?;
    using auto name=row.get(0)?;
    using auto count=row.get(1)?;
    println(name.view());
    println(count.view());
    return result::success();
}
