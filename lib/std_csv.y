#include <csv_writer.y>
#include <byte_buffer.y>
import std.bytes as bytes;
import std.collections as collections;
import std.result as result;
import std.text as strings;

result::Status csv_status(int code) {
    if(code==CSV_FIELD_TOO_LONG) { return result::failure_with(code,"CSV field exceeds 1024 UTF-8 bytes"); }
    if(code==CSV_INVALID) { return result::failure_with(code,"invalid UTF-8 or CSV field syntax"); }
    if(code<0) { return result::failure_with(code,"could not read or write CSV"); }
    return result::success();
}

result::Result<int> delimiter_byte(text delimiter) {
    if(len(delimiter)==1) {
        for(auto point in delimiter) {
            if(valid_csv_delimiter(point)) { return result::ok(point); }
        }
    }
    return result::err_with<int>(CSV_INVALID,"CSV delimiter must be one ASCII character other than NUL, quote, CR or LF");
}

result::Result<strings::OwnedText> decode_field(int points[],int count) {
    int data[CSV_FIELD_MAX_BYTES];
    int size=utf8_encode(points,count,data,len(data));
    if(size<0) { return result::err_with<strings::OwnedText>(CSV_INVALID,"invalid CSV field"); }
    ByteBuffer buffer;
    if(buffer.open(size)!=0) {
        return result::err_with<strings::OwnedText>(CSV_IO_ERROR,"could not allocate CSV field");
    }
    defer buffer.close();
    if(buffer.append(data,size)!=size) {
        return result::err_with<strings::OwnedText>(CSV_IO_ERROR,"could not copy CSV field");
    }
    return strings::from_utf8(bytes::Span(buffer.handle,0,size));
}

/// An independently owned row, with a distinct end-of-file state.
export class Row {
    private collections::TextList fields;
    private bool present;

    bool is_some() const { return present; }
    int size() const { return fields.size(); }
    result::Result<strings::OwnedText> get(int index) const { return fields.get(index); }

    result::Status read(ref CsvReader input) {
        int points[1025];
        int length[1];
        while(true) {
            int status=input.next(points,len(points),length);
            if(status==CSV_EOF) { return result::success(); }
            csv_status(status)?;
            using auto field=decode_field(points,length[0])?;
            fields.append(field.view())?;
            if(input.row_ended()==1) {
                present=true;
                return result::success();
            }
        }
    }

    void close() {
        fields.close();
        present=false;
    }
};

export class Reader {
    private CsvReader source;
    private bool failed;

    result::Status open(text path,bool bom) {
        csv_status(source.open(path,bom))?;
        failed=false;
        return result::success();
    }

    result::Status open(text path,bool bom,text delimiter) {
        let point=delimiter_byte(delimiter)?;
        csv_status(source.open(path,bom,point))?;
        failed=false;
        return result::success();
    }

    result::Result<Row> read_row() {
        if(failed) { return result::err_with<Row>(CSV_IO_ERROR,"reopen the CSV reader after an error"); }
        using auto row=Row();
        auto status=row.read(&source);
        if(!status.is_ok()) {
            failed=true;
            status?;
        }
        return move(row);
    }

    void close() { source.close(); }
};

export result::Result<Reader> open(text path,bool bom=true) {
    using auto reader=Reader();
    reader.open(path,bom)?;
    return move(reader);
}

/// Open a CSV file using a chosen ASCII field delimiter.
export result::Result<Reader> open(text path,text delimiter,bool bom=true) {
    using auto reader=Reader();
    reader.open(path,bom,delimiter)?;
    return move(reader);
}

result::Status check_width(text value) {
    if(strings::byte_size(value)>CSV_FIELD_MAX_BYTES) {
        return csv_status(CSV_FIELD_TOO_LONG);
    }
    return result::success();
}

/// Stages CSV rows until finish() publishes the complete file.
export class Writer {
    private CsvWriter destination;

    result::Status open(text path,bool bom) {
        return csv_status(destination.begin(path,bom));
    }

    result::Status open(text path,bool bom,text delimiter) {
        let point=delimiter_byte(delimiter)?;
        return csv_status(destination.begin(path,bom,point));
    }

    result::Status write_row(const text fields[]) {
        for(auto field in fields) { check_width(field)?; }
        for(auto field in fields) { csv_status(destination.write_field(field))?; }
        return csv_status(destination.end_row());
    }

    result::Status finish() { return csv_status(destination.commit()); }
    void close() { destination.abort(); }
};

export result::Result<Writer> create(text path,bool bom=false) {
    using auto writer=Writer();
    writer.open(path,bom)?;
    return move(writer);
}

/// Create an atomic CSV writer using a chosen ASCII field delimiter.
export result::Result<Writer> create(text path,text delimiter,bool bom=false) {
    using auto writer=Writer();
    writer.open(path,bom,delimiter)?;
    return move(writer);
}
