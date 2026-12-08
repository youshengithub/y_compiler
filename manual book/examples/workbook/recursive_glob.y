result::Status main() {
    using auto directory=path("examples/workbook/fixtures/listing")?;
    using auto flat=directory.glob("*.txt")?;
    using auto recursive=directory.rglob("*.txt")?;
    recursive.sort()?;
    println(flat.size());
    println(recursive.size());
    for(auto match in recursive) {
        using auto file=path(match)?;
        using auto name=file.name()?;
        println(name.view());
    }
    return result::success();
}
