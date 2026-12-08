result::Status main() {
    auto bytes = b"\x00\xff\x20";
    using auto base64 = encoding::to_base64(bytes)?;
    println(base64.view());

    using auto raw = encoding::from_base64(base64.view())?;
    using auto hex = encoding::to_hex(raw.view(), uppercase=true)?;
    println(hex.view());

    using auto component = encoding::url_quote("梨/青 +")?;
    println(component.view());
    using auto restored = encoding::url_unquote(component.view())?;
    println(restored.view());
    return result::success();
}
