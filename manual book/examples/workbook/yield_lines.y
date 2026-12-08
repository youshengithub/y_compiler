generator text lines(text filename) {
    using auto reader = fs::open(filename)?;
    while (true) {
        using auto row = reader.read_line()?;
        if (!row.is_some()) { return; }
        yield row.value()?;
    }
}

result::Status main() {
    text filename = "examples/workbook/fixtures/python_lines.txt";
    for (auto index, auto line in lines(filename)) {
        println(f"{index} {line}");
        if (index == 1) { break; }
    }
    println("读取结束");
    return result::success();
}
