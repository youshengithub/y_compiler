result::Status main() {
    using auto file=args::get(0)?;
    using auto reader=csv::open(file.view())?;
    int rows=0;
    while(true) {
        using auto row=reader.read_row()?;
        if(!row.is_some()) { break; }
        using auto first=row.get(0)?;
        println(first.view());
        rows++;
    }
    println(f"共 {rows} 行");
    return result::success();
}
