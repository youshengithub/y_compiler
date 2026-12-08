#include <json.y>
#include <json_writer.y>
import std.bytes as bytes;
import std.result as result;
import std.text as strings;

#include <json_document.y>

/// Syntax check with an error offset measured in Unicode code points.
export data class Validation {
    bool valid;
    int error_index;
    int input_error;
};

Validation check_reader(ref JsonReader reader) {
    int event=reader.next();
    while(event>JSON_END) { event=reader.next(); }
    return Validation(event==JSON_END, reader.error_index(), reader.input_error());
}

/// Validate one JSON value, including all trailing input.
export result::Result<Validation> validate(text document) {
    JsonReader reader;
    if(reader.init(document)!=0) {
        return result::err_with<Validation>(-2, "in-memory JSON document is too long");
    }
    return result::ok(check_reader(&reader));
}

/// Validate a UTF-8 file while reading only the current token into memory.
export result::Result<Validation> validate_file(text path) {
    JsonReader reader;
    if(reader.open_file(path)!=0) {
        return result::err_with<Validation>(-1, "could not open the JSON file");
    }
    auto validation=check_reader(&reader);
    if(reader.close()!=0) {
        return result::err_with<Validation>(-1, "could not close the JSON file");
    }
    return result::ok(validation);
}

/// Decode a complete JSON string literal into ordinary Unicode text.
export result::Result<strings::OwnedText> unquote(text document) {
    JsonReader reader;
    if(reader.init(document)!=0 || reader.next()!=JSON_STRING) {
        return result::err_with<strings::OwnedText>(-1, "expected a JSON string");
    }
    ByteBuffer buffer;
    if(buffer.open(0)!=0) {
        return result::err_with<strings::OwnedText>(-1, "could not allocate the decoded string");
    }
    defer buffer.close();
    int length=append_json_token(&reader,&buffer)?;
    if(reader.next()!=JSON_END) {
        return result::err_with<strings::OwnedText>(-1, "expected exactly one JSON string");
    }
    return strings::from_utf8(bytes::Span(buffer.handle,0,length));
}

result::Status write_status(int code) {
    if(code!=0) { return result::failure_with(code,"could not encode the JSON value"); }
    return result::success();
}

result::Status render_number(ref JsonWriter writer,Value value) {
    using auto number=value.number_text()?;
    int points[JSON_TOKEN_LIMIT];
    for(auto index,auto point in number.view()) { points[index]=point; }
    return write_status(writer.write_literal(points,len(number.view())));
}

result::Status render_value(ref JsonWriter writer,Value value) {
    if(value.is_null()) { return write_status(writer.write_null()); }
    if(value.is_bool()) { return write_status(writer.write_boolean(value.as_bool()?)); }
    if(value.is_string()) {
        using auto decoded=value.as_text()?;
        return write_status(writer.write_string(decoded.view()));
    }
    if(value.is_number()) { return render_number(&writer,value); }

    bool object=value.is_object();
    int count=value.size()?;
    write_status((object)?writer.begin_object():writer.begin_array())?;
    for(int index=0;index<count;index++) {
        let child=value.at(index)?;
        if(object) {
            using auto name=child.key()?;
            write_status(writer.key(name.view()))?;
        }
        render_value(&writer,child)?;
    }
    return write_status((object)?writer.end_object():writer.end_array());
}

result::Result<strings::OwnedText> finish_buffer(ref JsonWriter writer) {
    int length=writer.seal_buffer();
    if(length<0) { return result::err_with<strings::OwnedText>(-1,"could not complete the encoded JSON"); }
    return strings::from_utf8(bytes::Span(writer.buffer_handle(),0,length));
}

result::Status write_json(ref JsonWriter writer,Value value) {
    return render_value(&writer,value);
}

result::Status write_json(ref JsonWriter writer,text value) {
    return write_status(writer.write_string(value));
}

result::Status write_json(ref JsonWriter writer,int value) {
    return write_status(writer.write_i64(value));
}

result::Status write_json(ref JsonWriter writer,real value) {
    if(!is_finite_real(value)) { return result::failure_with(-1,"JSON numbers must be finite"); }
    return write_status(writer.write_real_scalar(value));
}

result::Status write_json(ref JsonWriter writer,bool value) {
    return write_status(writer.write_boolean(value));
}

result::Status write_array<T>(ref JsonWriter writer,const T values[]) {
    write_status(writer.begin_array())?;
    for(auto value in values) { write_json(&writer,value)?; }
    return write_status(writer.end_array());
}

result::Result<strings::OwnedText> stringify_value<T>(T value) {
    JsonWriter writer;
    if(writer.open_buffer()!=0) {
        return result::err_with<strings::OwnedText>(-1,"could not allocate JSON output");
    }
    defer writer.abort();
    write_json(&writer,value)?;
    return finish_buffer(&writer);
}

result::Result<strings::OwnedText> stringify_array<T>(const T values[]) {
    JsonWriter writer;
    if(writer.open_buffer()!=0) {
        return result::err_with<strings::OwnedText>(-1,"could not allocate JSON output");
    }
    defer writer.abort();
    write_array<T>(&writer,values)?;
    return finish_buffer(&writer);
}

result::Status write_value_file<T>(text path,T value) {
    JsonWriter writer;
    if(writer.open_file(path)!=0) {
        return result::failure_with(-1,"could not open the JSON destination");
    }
    defer writer.abort();
    write_json(&writer,value)?;
    if(writer.commit()!=0) { return result::failure_with(-1,"could not publish the JSON file"); }
    return result::success();
}

result::Status write_array_file<T>(text path,const T values[]) {
    JsonWriter writer;
    if(writer.open_file(path)!=0) {
        return result::failure_with(-1,"could not open the JSON destination");
    }
    defer writer.abort();
    write_array<T>(&writer,values)?;
    if(writer.commit()!=0) { return result::failure_with(-1,"could not publish the JSON file"); }
    return result::success();
}

/// Encode a parsed value, preserving member order and original number spellings.
export result::Result<strings::OwnedText> stringify(Value value) { return stringify_value<Value>(value); }

/// Encode ordinary text as a JSON string literal.
export result::Result<strings::OwnedText> stringify(text value) { return stringify_value<text>(value); }

/// Encode a signed integer as a decimal JSON number.
export result::Result<strings::OwnedText> stringify(int value) { return stringify_value<int>(value); }

/// Encode a finite real as a JSON number, preserving signed zero.
export result::Result<strings::OwnedText> stringify(real value) { return stringify_value<real>(value); }

/// Encode a boolean as true or false.
export result::Result<strings::OwnedText> stringify(bool value) { return stringify_value<bool>(value); }

/// Encode a one-dimensional array or slice as a JSON array.
export result::Result<strings::OwnedText> stringify(const int values[]) { return stringify_array<int>(values); }
export result::Result<strings::OwnedText> stringify(const real values[]) { return stringify_array<real>(values); }
export result::Result<strings::OwnedText> stringify(const bool values[]) { return stringify_array<bool>(values); }
export result::Result<strings::OwnedText> stringify(const text values[]) { return stringify_array<text>(values); }

/// Publish a complete encoded JSON value to a UTF-8 file.
export result::Status write_file(text path,Value value) { return write_value_file<Value>(path,value); }
export result::Status write_file(text path,text value) { return write_value_file<text>(path,value); }
export result::Status write_file(text path,int value) { return write_value_file<int>(path,value); }
export result::Status write_file(text path,real value) { return write_value_file<real>(path,value); }
export result::Status write_file(text path,bool value) { return write_value_file<bool>(path,value); }
export result::Status write_file(text path,const int values[]) { return write_array_file<int>(path,values); }
export result::Status write_file(text path,const real values[]) { return write_array_file<real>(path,values); }
export result::Status write_file(text path,const bool values[]) { return write_array_file<bool>(path,values); }
export result::Status write_file(text path,const text values[]) { return write_array_file<text>(path,values); }

/// Write one JSON string value and publish the completed UTF-8 file atomically.
export result::Status write_string_file(text path,text value) { return write_file(path,value); }
