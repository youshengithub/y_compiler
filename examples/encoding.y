result::Status main() {
    auto raw=b"\x00\xff\x20";
    using auto encoded=encoding::to_base64(raw)?;
    println(encoded.view());

    using auto decoded=encoding::from_base64(encoded.view())?;
    using auto hex=encoding::to_hex(decoded.view(),uppercase=true)?;
    println(hex.view());

    using auto path=encoding::url_quote("梨🍐/青 +")?;
    println(path.view());
    using auto restored=encoding::url_unquote(path.view())?;
    println(restored.view());
    return result::success();
}
