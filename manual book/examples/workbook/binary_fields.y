result::Status main() {
    let format = ">2H 3x q";
    using auto data = binary::pack(format, [7, 256, -1])?;
    using auto shown = encoding::to_hex(data.view())?;
    println(data.size());
    println(shown.view());

    using auto values = binary::unpack(format, data.view())?;
    for (auto value in values) { println(value); }
    return result::success();
}
