int acquisitions;

result::Result<collections::TextList> acquire_fields() {
    acquisitions++;
    return split("短,长", ",");
}

auto first_width() {
    try {
        for(auto field in split("山丘|河", "|")?) { return len(field); }
    } catch(result::Error error) {
        return error.code;
    }
    return 0;
}

result::Status main() {
    using auto fields=split("甲,,乙", ",")?;
    for(auto index,auto field in fields) {
        if(index==0) {
            fields.set(0, "新")?;
            fields.append("尾")?;
        }
        if(len(field)==0) { continue; }
        println(index);
        println(field);
    }
    for(auto field in fields) {
        fields.clear();
        println(field);
        break;
    }
    for(auto field in fields) { println("unexpected"); }

    using auto words=list(["青", "绿"])?;
    for(auto word in words) {
        for(auto inner in words) {
            bool same=word==inner;
            if(same) { continue; }
            println(inner);
            break;
        }
        println(word);
    }

    try {
        for(auto word in words) {
            result::failure_with(-7, "stop")?;
        }
    } catch(result::Error error) {
        println(error.code);
    }
    println(first_width());
    for(auto index,auto field in acquire_fields()?) {
        if(index==0) { continue; }
        println(field);
        break;
    }
    println(acquisitions);
    try {
        for(auto field in split("跳过", "")?) { println("unexpected"); }
    } catch(result::Error error) {
        println(error.code);
    }
    for(auto field in split("局部", ",")?) {
        try {
            result::failure_with(-4, field)?;
        } catch(result::Error error) {
            println(error.message);
        }
    }
    return result::success();
}
