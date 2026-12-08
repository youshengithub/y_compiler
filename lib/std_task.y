#include <thread_group.y>
#include <memory.y>
import std.option as option;
import std.result as result;

int message_cells<T:plain>() {
    T values[2];
    return &values[1]-&values[0];
}

/// A bounded queue that copies plain values between workers.
export class Channel<T:plain> {
    private int handle;

    // Attach to a channel created by open<T>. Share only with workers using the same T.
    void init(int identifier) {
        handle=identifier;
    }

    int id() const { return handle; }

    result::Status send(T value) const {
        int cells=message_cells<T>();
        if(cells<1 || cells>255) { return result::failure_with(-1, "channel message is too large"); }
        int record[256];
        record[0]=cells;
        array_move(&record[1],&value,cells);
        if(channel_send_record(handle,record,cells+1)!=1) {
            return result::failure_with(-1, "channel is closed or sealed");
        }
        return result::success();
    }

    result::Result<option::Option<T>> receive(int timeout_ms=-1) const {
        int cells=message_cells<T>();
        if(cells<1 || cells>255) {
            return result::err_with<option::Option<T>>(-1, "channel message is too large");
        }
        int record[255];
        int count[1];
        int status=channel_receive_record_for(handle,record,cells,count,timeout_ms);
        if(status==0) { return result::ok(option::none<T>()); }
        if(status==-2) { return result::err_with<option::Option<T>>(-2, "channel receive timed out"); }
        if(status!=1 || count[0]!=cells) {
            return result::err_with<option::Option<T>>(-1, "channel is closed or has an incompatible message");
        }
        T value;
        array_move(&value,record,cells);
        return result::ok(option::some(value));
    }

    result::Status seal() const {
        if(channel_seal(handle)!=0) { return result::failure_with(-1, "could not seal channel"); }
        return result::success();
    }

    void close() {
        if(handle>0) {
            channel_close(handle);
            handle=0;
        }
    }
};

export result::Result<Channel<T>> open<T:plain>(int capacity) {
    int cells=message_cells<T>();
    if(cells<1 || cells>255 || capacity<1 || capacity>256/(cells+1)) {
        return result::err_with<Channel<T>>(-1, "channel capacity exceeds 256 cells including message headers");
    }
    int handle=channel_new(capacity*(cells+1));
    if(handle<=0) { return result::err_with<Channel<T>>(-1, "could not open a channel"); }
    return result::ok(Channel<T>(handle));
}

/// Join workers together and share a cooperative cancellation signal.
export class TaskGroup {
    private ThreadGroup workers;
    private int cancellation;

    result::Result<int> start(int entry) {
        if(cancellation==0) { cancellation=atomic_new(0); }
        if(cancellation<=0) { return result::err_with<int>(-1, "could not allocate cancellation signal"); }
        if(cancelled(cancellation)) { return result::err_with<int>(-2, "task group was cancelled"); }
        int slot=workers.start(entry,cancellation);
        if(slot<0) { return result::err_with<int>(-1, "could not start task"); }
        return result::ok(slot);
    }

    result::Status cancel() {
        if(cancellation==0) { cancellation=atomic_new(0); }
        if(cancellation<=0 || atomic_store(cancellation,1)!=0) {
            return result::failure_with(-1, "could not signal cancellation");
        }
        return result::success();
    }

    result::Status wait() {
        if(workers.wait()!=0) { return result::failure_with(-1, "could not join the task group"); }
        for(int index=0;index<workers.size();index++) {
            if(workers.status(index)!=0) { return result::failure_with(-2, "task failed"); }
        }
        return result::success();
    }

    result::Result<int> value(int index) {
        int output[1];
        if(workers.result(index,output)!=0) {
            return result::err_with<int>(-1, "task result is unavailable");
        }
        return result::ok(output[0]);
    }

    void close() {
        discard this.wait();
        if(cancellation>0) { atomic_close(cancellation); }
        cancellation=0;
        workers.clear();
    }
};

export bool cancelled(int token) {
    int pending[1];
    return atomic_load(token,pending)!=0 || pending[0]!=0;
}
