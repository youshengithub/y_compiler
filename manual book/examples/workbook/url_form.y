import std.encoding as encoding;

result::Status main() {
    using auto encoded=encoding::url_quote_plus("a b+c/中文")?;
    using auto decoded=encoding::url_unquote_plus(encoded.view())?;
    println(encoded.view());
    println(decoded.view());
    return result::success();
}
