#include <number_buffer.y>

#define JSON_NODE_WIDTH 9
#define JSON_NODE_KIND 0
#define JSON_NODE_FIRST 1
// This cell tracks the last child during parsing, then the first indexed child.
#define JSON_NODE_CHILDREN 2
#define JSON_NODE_NEXT 3
#define JSON_NODE_COUNT 4
#define JSON_NODE_KEY 5
#define JSON_NODE_KEY_SIZE 6
#define JSON_NODE_VALUE 7
#define JSON_NODE_VALUE_SIZE 8

result::Result<int> append_json_token(ref JsonReader reader,ref ByteBuffer storage) {
    int points[4097];
    int count=reader.copy_text(points,len(points));
    if(count<0) { return result::err_with<int>(-1,"could not read the JSON token"); }
    int encoded[16384];
    int size=utf8_encode(points,count,encoded,len(encoded));
    if(size<0 || storage.append(encoded,size)!=size) {
        return result::err_with<int>(-1,"could not store the JSON token");
    }
    return result::ok(size);
}

/// Read-only view of a value in an open JSON document.
export class Value {
    private NumberBuffer<int> nodes;
    private bytes::Span content;
    private int location;

    void init(NumberBuffer<int> storage,bytes::Span tokens,int index) {
        nodes=storage;
        content=tokens;
        location=index;
    }

    private int field(int offset) const {
        int value;
        if(nodes.get(location+offset,&value)!=1) { return -1; }
        return value;
    }

    private result::Result<strings::OwnedText> token(int offset,int length) const {
        if(offset<0 || length<0) {
            return result::err_with<strings::OwnedText>(-1,"JSON value does not have this token");
        }
        return strings::from_utf8(content.slice(offset,length)?);
    }

    bool is_object() const { return this.field(JSON_NODE_KIND)==JSON_OBJECT; }
    bool is_array() const { return this.field(JSON_NODE_KIND)==JSON_ARRAY; }
    bool is_string() const { return this.field(JSON_NODE_KIND)==JSON_STRING; }
    bool is_number() const { return this.field(JSON_NODE_KIND)==JSON_NUMBER; }
    bool is_null() const { return this.field(JSON_NODE_KIND)==JSON_NULL; }
    bool is_bool() const {
        int kind=this.field(JSON_NODE_KIND);
        return kind==JSON_TRUE || kind==JSON_FALSE;
    }

    result::Result<int> size() const {
        if(!this.is_object() && !this.is_array()) {
            return result::err_with<int>(-1,"size requires a JSON object or array");
        }
        return result::ok(this.field(JSON_NODE_COUNT));
    }

    result::Result<strings::OwnedText> key() const {
        return this.token(this.field(JSON_NODE_KEY),this.field(JSON_NODE_KEY_SIZE));
    }

    result::Result<strings::OwnedText> as_text() const {
        if(!this.is_string()) { return result::err_with<strings::OwnedText>(-1,"expected a JSON string"); }
        return this.token(this.field(JSON_NODE_VALUE),this.field(JSON_NODE_VALUE_SIZE));
    }

    result::Result<strings::OwnedText> number_text() const {
        if(!this.is_number()) { return result::err_with<strings::OwnedText>(-1,"expected a JSON number"); }
        return this.token(this.field(JSON_NODE_VALUE),this.field(JSON_NODE_VALUE_SIZE));
    }

    result::Result<int> as_int() const {
        using auto digits=this.number_text()?;
        return strings::parse_int(digits.view());
    }

    result::Result<real> as_real() const {
        using auto digits=this.number_text()?;
        return strings::parse_real(digits.view());
    }

    result::Result<bool> as_bool() const {
        if(!this.is_bool()) { return result::err_with<bool>(-1,"expected a JSON boolean"); }
        bool value=this.field(JSON_NODE_KIND)==JSON_TRUE;
        return result::ok(value);
    }

    borrow result::Result<Value> at(int index) const {
        int length=this.size()?;
        if(index<0) { index+=length; }
        if(index<0 || index>=length) {
            return result::err_with<Value>(-1,"JSON element index is out of bounds");
        }
        int start=this.field(JSON_NODE_CHILDREN);
        int selected;
        if(start<0 || nodes.get(start+index,&selected)!=1) {
            return result::err_with<Value>(-1,"JSON child is unavailable");
        }
        return result::ok(Value(nodes,content,selected));
    }

    borrow result::Result<Value> get(text key) const {
        if(!this.is_object()) { return result::err_with<Value>(-1,"a key requires a JSON object"); }
        int selected=-1;
        int child=this.field(JSON_NODE_FIRST);
        while(child>=0) {
            Value candidate=Value(nodes,content,child);
            using auto label=candidate.key()?;
            if(label.view()==key) { selected=child; }
            child=candidate.field(JSON_NODE_NEXT);
        }
        if(selected<0) { return result::err_with<Value>(-1,"JSON object has no such key"); }
        return result::ok(Value(nodes,content,selected));
    }
};

/// Owns the parsed values and the decoded token text.
export class Document {
    private NumberBuffer<int> nodes;
    private ByteBuffer content;

    private result::Status attach(int parent,int child) {
        int last;
        int count;
        if(nodes.get(parent+JSON_NODE_CHILDREN,&last)!=1 || nodes.get(parent+JSON_NODE_COUNT,&count)!=1) {
            return result::failure_with(-1,"could not read the JSON parent");
        }
        int link=(last<0)?parent+JSON_NODE_FIRST:last+JSON_NODE_NEXT;
        if(nodes.set(link,child)!=1 || nodes.set(parent+JSON_NODE_CHILDREN,child)!=1
                || nodes.set(parent+JSON_NODE_COUNT,count+1)!=1) {
            return result::failure_with(-1,"could not attach the JSON child");
        }
        return result::success();
    }

    private result::Status index_children() {
        // Build contiguous child indexes after the fixed-width values in the same buffer.
        int values=nodes.length();
        for(int parent=0;parent<values;parent+=JSON_NODE_WIDTH) {
            int child;
            if(nodes.get(parent+JSON_NODE_FIRST,&child)!=1) {
                return result::failure_with(-1,"could not read the JSON child list");
            }
            if(child<0) { continue; }
            int first=nodes.length();
            while(child>=0) {
                if(nodes.append(child)!=1 || nodes.get(child+JSON_NODE_NEXT,&child)!=1) {
                    return result::failure_with(-1,"could not index the JSON children");
                }
            }
            if(nodes.set(parent+JSON_NODE_CHILDREN,first)!=1) {
                return result::failure_with(-1,"could not store the JSON child index");
            }
        }
        return result::success();
    }

    result::Status load(ref JsonReader reader) {
        if(nodes.open()!=0 || content.open(0)!=0) {
            return result::failure_with(-1,"could not allocate the JSON document");
        }
        int parents[64];
        int depth=0;
        int key=-1;
        int key_size=0;
        for(int event=reader.next();event>JSON_END;event=reader.next()) {
            if(event==JSON_KEY) {
                key=content.size();
                key_size=append_json_token(&reader,&content)?;
                continue;
            }
            if(event==JSON_OBJECT_END || event==JSON_ARRAY_END) {
                if(depth==0) { return result::failure_with(-1,"unexpected JSON container end"); }
                depth--;
                continue;
            }
            int value=-1;
            int value_size=0;
            if(event==JSON_STRING || event==JSON_NUMBER) {
                value=content.size();
                value_size=append_json_token(&reader,&content)?;
            }
            int row[JSON_NODE_WIDTH]=[event,-1,-1,-1,0,key,key_size,value,value_size];
            int location=nodes.length();
            if(nodes.extend(row)!=len(row)) {
                return result::failure_with(-1,"could not store the JSON value");
            }
            if(depth>0) { this.attach(parents[depth-1],location)?; }
            if(event==JSON_OBJECT || event==JSON_ARRAY) {
                if(depth==len(parents)) { return result::failure_with(-1,"JSON nesting is too deep"); }
                parents[depth]=location;
                depth++;
            }
            key=-1;
            key_size=0;
        }
        if(reader.error_index()>=0) { return result::failure_with(-1,"invalid JSON document"); }
        return this.index_children();
    }

    borrow result::Result<Value> root() const {
        if(nodes.length()<JSON_NODE_WIDTH) { return result::err_with<Value>(-1,"JSON document is empty"); }
        return result::ok(Value(nodes,bytes::Span(content.handle,0,content.size()),0));
    }

    void close() {
        nodes.close();
        content.close();
    }
};

/// Parse a complete JSON value from text.
export result::Result<Document> parse(text source) {
    JsonReader reader;
    if(reader.init(source)!=0) {
        return result::err_with<Document>(-2,"in-memory JSON document is too long");
    }
    using auto document=Document();
    document.load(&reader)?;
    return move(document);
}

/// Parse a JSON value from a UTF-8 file.
export result::Result<Document> parse_file(text path) {
    JsonReader reader;
    if(reader.open_file(path)!=0) {
        return result::err_with<Document>(-1,"could not open the JSON file");
    }
    using auto document=Document();
    auto parsed=document.load(&reader);
    int closed=reader.close();
    parsed?;
    if(closed!=0) { return result::err_with<Document>(-1,"could not close the JSON file"); }
    return move(document);
}
