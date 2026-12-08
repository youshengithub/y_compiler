int produced;
int closed;

void finish() { closed++; }

generator int emit(int limit) {
    defer finish();
    int offset=0;
    while(offset<limit) {
        produced++;
        yield offset;
        offset++;
    }
    yield 50;
}

generator text lines(text filename) {
    using auto reader=fs::open(filename)?;
    while(true) {
        using auto row=reader.read_line()?;
        if(!row.is_some()) { return; }
        yield row.value()?;
    }
}

generator int fail_after_one() {
    defer finish();
    yield 8;
    result::failure_with(-8,"producer failed")?;
}

result::Status main() {
    int offset=40;
    for(auto index,auto number in emit(limit=10)) {
        if(index==0) { continue; }
        for(auto nested in range(3)) { break; }
        println(offset+number);
        if(index==2) { break; }
    }
    println(produced);
    println(closed);
    text filename="manual book/examples/workbook/fixtures/python_lines.txt";
    for(auto line in lines(filename)) {
        println(line);
        break;
    }
    int count=0;
    for(auto line in lines(filename)) { count++; }
    println(count);

    try {
        for(auto value in fail_after_one()) { println(value); }
    } catch(result::Error error) {
        println(error.message);
    }
    try {
        for(auto value in emit(3)) {
            result::failure_with(-2,"consumer failed")?;
        }
    } catch(result::Error error) {
        println(error.message);
    }
    println(closed);
    for(auto value in emit(1)) { println(value); }
    println(closed);
    return result::success();
}
