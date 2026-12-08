#include <byte_buffer.y>
import std.result as result;

int append_utf8(int handle,text value) {
    asm("HOST append_utf8_bytes\n");
    return EAX;
}

// The slice supplies the address and the last cell count to the host call.
int append_byte_values(int operation,int handle,int offset,const int values[]) {
    asm("HOST byte_buffer_call\n");
    return EAX;
}

export class Span {
    // The native byte-span argument reads this descriptor in field order.
    private int handle;
    private int offset;
    private int length;

    void init(int owner, int start, int count) {
        handle=0;
        offset=0;
        length=0;
        auto available=byte_buffer_call(3, owner, 0, 0, 0);
        if(available>=0 && start>=0 && start<=available && count>=0 && count<=available-start) {
            handle=owner;
            offset=start;
            length=count;
        }
    }

    int size() const {
        return length;
    }

    bool is_writable() const {
        return handle>0 && byte_buffer_call(3, handle, 0, 0, 0)>=0;
    }

    borrow result::Result<Span> slice(int start, int count) const {
        if(start<0 || start>length || count<0 || count>length-start) {
            return result::err_with<Span>(-1, "byte span is out of bounds");
        }
        auto selected=Span(handle, offset+start, count);
        if(selected.handle==0) { return result::err_with<Span>(-1, "byte buffer has been closed"); }
        return result::ok<Span>(selected);
    }

    result::Result<int> get(int index) const {
        if(index<0 || index>=length) { return result::err_with<int>(-1, "byte index is out of bounds"); }
        int value=0;
        if(byte_buffer_call(5, handle, offset+index, &value, 1)!=1) {
            return result::err_with<int>(-1, "byte buffer has been closed");
        }
        return result::ok<int>(value);
    }

    /// Fill the entire output slice from the chosen offset.
    result::Status read_into(int output[],int start=0) const {
        int count=len(output);
        if(start<0 || start>length || count>length-start) {
            return result::failure_with(-1, "byte read exceeds the span");
        }
        int address=0;
        if(count>0) { address=&output[0]; }
        if(byte_buffer_call(5, handle, offset+start, address, count)!=count) {
            return result::failure_with(-1, "byte buffer has been closed");
        }
        return result::success();
    }

    result::Result<int> read_u32_le(int index) const {
        if(index<0 || index>length-4) { return result::err_with<int>(-1, "32-bit read is out of bounds"); }
        int data[4];
        if(byte_buffer_call(5, handle, offset+index, &data[0], len(data))!=len(data)) {
            return result::err_with<int>(-1, "byte buffer has been closed");
        }
        return result::ok(data[0]+256*data[1]+65536*data[2]+16777216*data[3]);
    }

    result::Status set(int index, int value) const {
        if(index<0 || index>=length) { return result::failure_with(-1, "byte index is out of bounds"); }
        if(value<0 || value>255) { return result::failure_with(-1, "byte value must be between 0 and 255"); }
        if(handle<0) { return result::failure_with(-1, "byte span is read-only"); }
        if(byte_buffer_call(6, handle, offset+index, &value, 1)!=1) {
            return result::failure_with(-1, "byte buffer has been closed");
        }
        return result::success();
    }

    result::Status copy_to(Span destination) const {
        if(destination.handle<0) { return result::failure_with(-1, "destination byte span is read-only"); }
        if(length>destination.length) { return result::failure_with(-1, "destination byte span is too small"); }
        int source[2]=[handle,offset];
        if(byte_buffer_call(BYTE_BUFFER_COPY, destination.handle, destination.offset, &source[0], length)!=length) {
            return result::failure_with(-1, "could not copy using a closed byte buffer");
        }
        return result::success();
    }

    result::Result<int> crc32() const {
        auto checksum=byte_buffer_call(8, handle, offset, 0, length);
        if(checksum<0) { return result::err_with<int>(checksum, "byte buffer has been closed"); }
        return result::ok(checksum);
    }

    result::Result<int> update_crc32(int state, int count) const {
        if(count<0 || count>length) { return result::err_with<int>(-1, "byte span is out of bounds"); }
        auto checksum=byte_buffer_call(10, handle, offset, state, count);
        if(checksum<0) { return result::err_with<int>(checksum, "could not update CRC32 from byte span"); }
        return result::ok(checksum);
    }

    result::Result<int> read_from_file(int file) const {
        if(handle<0) { return result::err_with<int>(-1, "destination byte span is read-only"); }
        auto count=byte_buffer_file_call(3, handle, file, offset, length);
        if(count<0) { return result::err_with<int>(count, "could not read the file into the byte span"); }
        return result::ok(count);
    }

    result::Status write_to_file(int file) const {
        int written=0;
        do {
            auto count=byte_buffer_file_call(2, handle, file, offset+written, length-written);
            if(count<0 || (count==0 && written<length)) {
                return result::failure_with(-1, "could not write the byte span");
            }
            written+=count;
        } while(written<length);
        return result::success();
    }
};

export class Buffer {
    private int handle;
    private int length;

    void init(int owner, int count) {
        handle=owner;
        length=count;
    }

    int size() const {
        return length;
    }

    borrow Span view() const {
        return Span(handle, 0, length);
    }

    result::Result<int> append_from_file(int file, int maximum) {
        auto count=byte_buffer_file_call(1, handle, file, 0, maximum);
        if(count<0) { return result::err_with<int>(-1, "could not append bytes from the file"); }
        length+=count;
        return result::ok(count);
    }

    /// Append integer cells whose values are all between 0 and 255.
    result::Status append(const int values[]) {
        int count=append_byte_values(7, handle, 0, values);
        if(count<0) { return result::failure_with(-1, "could not append the byte values"); }
        length+=count;
        return result::success();
    }

    result::Status append_text(text value) {
        auto count=append_utf8(handle,value);
        if(count<0) { return result::failure_with(-1, "could not append UTF-8 bytes"); }
        length+=count;
        return result::success();
    }

    void close() {
        if(handle>0) {
            byte_buffer_call(2, handle, 0, 0, 0);
            handle=0;
            length=0;
        }
    }
};

export result::Result<Buffer> adopt(int handle) {
    if(handle<=0) { return result::err_with<Buffer>(-1, "could not acquire packed bytes"); }
    auto count=byte_buffer_call(BYTE_BUFFER_CLAIM, handle, 0, 0, 0);
    if(count<0) { return result::err_with<Buffer>(-1, "byte buffer owner is invalid or already adopted"); }
    return result::ok<Buffer>(Buffer(handle, count));
}

export result::Result<Buffer> allocate(int count) {
    auto handle=byte_buffer_call(1, 0, 0, 0, count);
    if(handle<0) { return result::err_with<Buffer>(handle, "could not allocate the byte buffer"); }
    if(byte_buffer_call(4, handle, 0, 0, count)<0) {
        byte_buffer_call(2, handle, 0, 0, 0);
        return result::err_with<Buffer>(-1, "could not initialize the byte buffer");
    }
    return adopt(handle);
}

export result::Result<Buffer> with_capacity(int capacity) {
    auto handle=byte_buffer_call(1, 0, 0, 0, capacity);
    if(handle<0) { return result::err_with<Buffer>(handle, "could not allocate the byte buffer"); }
    return adopt(handle);
}

export int max_size() {
    return BYTE_BUFFER_MAX_BYTES;
}

export result::Result<Buffer> copy(Span source) {
    using auto buffer=allocate(source.size())?;
    source.copy_to(buffer.view())?;
    return move(buffer);
}
