result::Status main() {
    auto instant = time::parse_iso("1969-12-31T18:14:59.99-05:45")?;
    println(instant);
    using auto utc = time::format_iso(instant)?;
    println(utc.view());

    using auto local = time::format_iso(instant, offset_minutes=330)?;
    println(local.view());
    assert time::parse_iso(local.view())? == instant, "时间戳往返后发生变化";
    return result::success();
}
