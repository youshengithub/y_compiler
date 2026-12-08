import std.bytes as bytes;
import std.result as result;
import std.text as strings;

int open_response(int method, text url, text headers, int timeout_ms, bytes::Span body, ref int status) {
    asm("HOST http_open\n");
    return EAX;
}

int read_response(int handle, bytes::Span destination) {
    asm("HOST http_read\n");
    return EAX;
}

int response_header(int handle, text name) {
    asm("HOST http_header\n");
    return EAX;
}

void close_response(int handle) {
    asm("HOST http_close\n");
}

/// An open HTTP response. Read its body into writable byte spans.
export class Response {
    private int handle;
    private int code;

    void init(int owner, int status) {
        handle=owner;
        code=status;
    }

    int status() const { return code; }

    result::Result<strings::OptionalText> header(text name) const {
        return strings::adopt_optional(response_header(handle,name));
    }

    result::Result<int> read(bytes::Span destination) {
        int count=read_response(handle,destination);
        if(count<0) { return result::err_with<int>(-1, "could not read the HTTP response body"); }
        return result::ok(count);
    }

    void close() {
        if(handle>0) {
            close_response(handle);
            handle=0;
        }
    }
};

result::Result<Response> request(int method, text url, text headers, int timeout_ms, bytes::Span body) {
    int status=0;
    int handle=open_response(method,url,headers,timeout_ms,body,&status);
    if(handle<=0) { return result::err_with<Response>(-1, "HTTP request failed"); }
    return result::ok(Response(handle,status));
}

/// Open a GET response with validated headers and a transport timeout.
export result::Result<Response> get(text url, text headers=u8"", int timeout_ms=30000) {
    return request(0,url,headers,timeout_ms,b"");
}

/// Send a POST body from a byte span and open the response.
export result::Result<Response> post(text url, bytes::Span body, text headers=u8"", int timeout_ms=30000) {
    return request(1,url,headers,timeout_ms,body);
}
