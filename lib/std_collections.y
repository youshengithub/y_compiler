#include <number_buffer.y>
import std.option as option;
import std.result as result;
import std.text as strings;

export class Pair<A,B> {
    A first;
    B second;
};

export class Triple<A,B,C> {
    A first;
    B second;
    C third;
};

export borrow(first, second) Pair<A,B> pair<A,B>(A first, B second) {
    Pair<A,B> value;
    value.first=first;
    value.second=second;
    return value;
}

export borrow(first, second, third) Triple<A,B,C> triple<A,B,C>(A first, B second, C third) {
    Triple<A,B,C> value;
    value.first=first;
    value.second=second;
    value.third=third;
    return value;
}

int slice_boundary(int bound, int length) {
    if(bound<0) { bound+=length; }
    if(bound<0) { return 0; }
    if(bound>length) { return length; }
    return bound;
}

bool number_precedes<T:numeric>(T left, T right, bool reverse) {
    // NaNs compare after ordinary numbers in either direction.
    if(left!=left) { return false; }
    if(right!=right) { return true; }
    if(reverse) { return left>right; }
    return left<right;
}

class NumberListView<T:numeric> {
    private NumberBuffer<T> data;
    private int count;

    void init(NumberBuffer<T> source, int length) {
        data=source;
        count=length;
    }

    int size() const { return count; }

    result::Result<T> get(int index) const {
        T value;
        if(index<0 || index>=count || data.get(index,&value)!=1) {
            return result::err_with<T>(-1, "list view is unavailable or out of bounds");
        }
        return result::ok(value);
    }
};

export class List<T:numeric> {
    private NumberBuffer<T> data;
    private bool opened;

    private result::Status open() {
        if(!opened) {
            if(data.open()!=0) { return result::failure_with(-1, "could not allocate the list"); }
            opened=true;
        }
        return result::success();
    }

    int size() const {
        if(!opened) { return 0; }
        return data.length();
    }

    borrow NumberListView<T> borrow_data() const {
        return NumberListView<T>(data,this.size());
    }

    T sum() const {
        T total=0;
        int count=this.size();
        for(int index=0;index<count;index++) { total+=this.iteration_value(index); }
        return total;
    }

    private option::Option<T> extremum(bool smallest) const {
        int count=this.size();
        if(count==0) { return option::none<T>(); }
        T selected=this.iteration_value(0);
        for(int index=1;index<count;index++) {
            T value=this.iteration_value(index);
            if((smallest && value<selected) || (!smallest && value>selected)) { selected=value; }
        }
        return option::some(selected);
    }

    option::Option<T> min() const { return this.extremum(true); }

    option::Option<T> max() const { return this.extremum(false); }

    option::Option<int> index(T target,int start=0,int stop=9223372036854775807) const {
        int length=this.size();
        int first=slice_boundary(start,length);
        int last=slice_boundary(stop,length);
        for(int position=first;position<last;position++) {
            T value;
            if(data.get(position,&value)!=1) { return option::none<int>(); }
            if(value==target) { return option::some<int>(position); }
        }
        return option::none<int>();
    }

    bool contains(T target) const { return this.index(target).is_some(); }

    int count(T target) const {
        int matches=0;
        int length=this.size();
        for(int position=0;position<length;position++) {
            T value;
            if(data.get(position,&value)==1 && value==target) { matches++; }
        }
        return matches;
    }

    result::Result<bool> remove(T target) {
        auto found=this.index(target);
        if(!found.is_some()) { return result::ok(false); }
        discard this.pop(found.value())?;
        return result::ok(true);
    }

    result::Result<List<T>> section(int start=0, int stop=9223372036854775807) const {
        int length=this.size();
        int first=slice_boundary(start,length);
        int last=slice_boundary(stop,length);
        using auto output=List<T>();
        for(int index=first;index<last;index++) { output.append(this.iteration_value(index))?; }
        return move(output);
    }

    result::Result<List<T>> reversed() const {
        using auto output=List<T>();
        for(int position=this.size()-1;position>=0;position--) { output.append(this.get(position)?)?; }
        return move(output);
    }

    result::Status reverse() {
        if(this.size()<2) { return result::success(); }
        auto replacement=this.reversed()?;
        this.close();
        data=replacement.data;
        opened=replacement.opened;
        return result::success();
    }

    private result::Status merge_runs<F>(NumberBuffer<T> scratch,int first,int middle,int last,
                                         F precedes,bool reverse) {
        T right_first=this.get(middle)?;
        T left_last=this.get(middle-1)?;
        if(!precedes(right_first,left_last,reverse)) { return result::success(); }

        int left_count=middle-first;
        for(int index=0;index<left_count;index++) {
            T value=this.get(first+index)?;
            if(scratch.set(index,value)!=1) { return result::failure_with(-1,"could not copy a sort run"); }
        }

        int left=0;
        int right=middle;
        int output=first;
        while(left<left_count) {
            T earlier;
            if(scratch.get(left,&earlier)!=1) { return result::failure_with(-1,"could not read a sort run"); }
            if(right<last) {
                T later=this.get(right)?;
                if(precedes(later,earlier,reverse)) {
                    this.set(output,later)?;
                    right++;
                    output++;
                    continue;
                }
            }
            this.set(output,earlier)?;
            left++;
            output++;
        }
        return result::success();
    }

    /// Return an independently owned list in stable comparator order.
    result::Result<List<T>> sorted_by<F>(F precedes,bool reverse=false) const {
        using auto output=List<T>();
        int count=this.size();
        for(int index=0;index<count;index++) { output.append(this.get(index)?)?; }
        if(count<2) { return move(output); }
        NumberBuffer<T> scratch;
        defer scratch.close();
        // The last pass can have a left run longer than half the actual list.
        int capacity=1;
        while(capacity*2<count) { capacity*=2; }
        if(scratch.open(capacity)!=0 || scratch.resize(capacity)!=0) {
            return result::err_with<List<T>>(-1,"could not allocate sort storage");
        }
        for(int width=1;width<count;width*=2) {
            for(int first=0;first+width<count;first+=width*2) {
                int last=first+width*2;
                if(last>count) { last=count; }
                output.merge_runs(scratch,first,first+width,last,precedes,reverse)?;
            }
        }
        return move(output);
    }

    result::Status sort_by<F>(F precedes, bool reverse=false) {
        if(this.size()<2) { return result::success(); }
        auto replacement=this.sorted_by(precedes,reverse)?;
        this.close();
        data=replacement.data;
        opened=replacement.opened;
        return result::success();
    }

    result::Status sort(bool reverse=false) {
        return this.sort_by(&number_precedes<T>,reverse);
    }

    result::Result<List<T>> sorted(bool reverse=false) const {
        return this.sorted_by(&number_precedes<T>,reverse);
    }

    result::Status append(T value) {
        this.open()?;
        if(data.append(value)!=1) { return result::failure_with(-1, "could not grow the list"); }
        return result::success();
    }

    result::Status insert(int index, T value) {
        int count=this.size();
        int position=slice_boundary(index,count);
        if(position==count) { return this.append(value); }
        this.append(value)?;
        int tail=count-position;
        if(data.copy_cells(position+1,position,tail)!=tail) {
            data.resize(count);
            return result::failure_with(-1, "could not shift list items");
        }
        if(data.set(position,value)==1) { return result::success(); }
        data.copy_cells(position,position+1,tail);
        data.resize(count);
        return result::failure_with(-1, "could not insert the list item");
    }

    result::Status extend(const T values[]) {
        if(len(values)==0) { return result::success(); }
        this.open()?;
        if(data.extend(values)!=len(values)) { return result::failure_with(-1, "could not grow the list"); }
        return result::success();
    }

    result::Result<T> get(int index) const {
        int length=this.size();
        if(index<0) { index+=length; }
        if(index<0 || index>=length) { return result::err_with<T>(-1, "list index is out of bounds"); }
        T value;
        if(data.get(index, &value)!=1) { return result::err_with<T>(-1, "could not read the list"); }
        return result::ok(value);
    }

    private T iteration_value(int index) const {
        T value;
        data.get(index, &value);
        return value;
    }

    result::Status set(int index, T value) {
        int length=this.size();
        if(index<0) { index+=length; }
        if(index<0 || index>=length) { return result::failure_with(-1, "list index is out of bounds"); }
        if(data.set(index, value)!=1) { return result::failure_with(-1, "could not update the list"); }
        return result::success();
    }

    result::Result<T> pop(int index=-1) {
        T value=this.get(index)?;
        int count=this.size();
        if(index<0) { index+=count; }
        int tail=count-index-1;
        if(tail>0 && data.copy_cells(index,index+1,tail)!=tail) {
            return result::err_with<T>(-1, "could not shift list items");
        }
        if(data.resize(count-1)<0) {
            if(tail>0) { data.copy_cells(index+1,index,tail); }
            data.set(index,value);
            return result::err_with<T>(-1, "could not shorten the list");
        }
        return result::ok(value);
    }

    void close() {
        if(opened) {
            data.close();
            opened=false;
        }
    }

    void clear() { this.close(); }
};

export result::Result<List<T>> list<T:numeric>(const T values[]) {
    using auto items=List<T>();
    items.extend(values)?;
    return move(items);
}

export result::Result<List<T>> sorted<T:numeric>(const T values[], bool reverse=false) {
    using auto output=List<T>();
    for(auto value in values) { output.append(value)?; }
    output.sort(reverse)?;
    return move(output);
}

// The buffer stores row cells. The enclosing collection owns any text handles.
class RecordBuffer<T:record> {
    private ByteBuffer bytes;
    private int width;
    private int count;

    int size() const { return count; }

    result::Status append(T value) {
        if(width==0) {
            int cells=record_width(value);
            if(cells<=0 || bytes.open(0)!=0) { return result::failure_with(-1, "could not allocate the record list"); }
            width=cells;
        }
        if(byte_buffer_call(NUMBER_BUFFER_APPEND,bytes.handle,0,&value,width)!=width) {
            return result::failure_with(-1, "could not grow the record list");
        }
        count++;
        return result::success();
    }

    T read(int index) const {
        T value;
        byte_buffer_call(NUMBER_BUFFER_READ,bytes.handle,index*width,&value,width);
        return value;
    }

    result::Status set(int index, T value) {
        if(byte_buffer_call(NUMBER_BUFFER_WRITE,bytes.handle,index*width,&value,width)!=width) {
            return result::failure_with(-1, "could not update the record list");
        }
        return result::success();
    }

    void close() {
        bytes.close();
        width=0;
        count=0;
    }
};

export class RecordList<T:plain> {
    private RecordBuffer<T> rows;

    int size() const { return rows.size(); }

    result::Status append(T value) { return rows.append(value); }

    private T iteration_value(int index) const { return rows.read(index); }

    result::Result<T> get(int index) const {
        int count=rows.size();
        if(index<0) { index+=count; }
        if(index<0 || index>=count) { return result::err_with<T>(-1, "record list index is out of bounds"); }
        return result::ok(rows.read(index));
    }

    result::Status set(int index, T value) {
        int count=rows.size();
        if(index<0) { index+=count; }
        if(index<0 || index>=count) { return result::failure_with(-1, "record list index is out of bounds"); }
        return rows.set(index,value);
    }

    result::Result<RecordList<T>> section(int start=0, int stop=9223372036854775807) const {
        int first=slice_boundary(start,rows.size());
        int last=slice_boundary(stop,rows.size());
        using auto output=RecordList<T>();
        for(int index=first;index<last;index++) { output.append(rows.read(index))?; }
        return move(output);
    }

    void close() { rows.close(); }

    void clear() { this.close(); }
};

export result::Result<RecordList<T>> records<T:plain>(const T values[]) {
    using auto output=RecordList<T>();
    for(auto value in values) { output.append(value)?; }
    return move(output);
}

export class OwnedRecord<T:record> {
    private T data;
    private bool copied;

    result::Status capture(T value) {
        if(copied) { return result::failure_with(-1, "record snapshot already holds a value"); }
        if(record_retain(value)!=0) {
            return result::failure_with(-1, "could not copy the record text");
        }
        data=value;
        copied=true;
        return result::success();
    }

    borrow T view() const { return data; }

    void close() {
        if(copied) {
            record_release(data);
            copied=false;
        }
    }
};

export class TextRecordList<T:record> {
    private RecordBuffer<T> rows;

    int size() const { return rows.size(); }

    result::Status append(T value) {
        if(record_retain(value)!=0) { return result::failure_with(-1, "could not copy the record text"); }
        auto inserted=rows.append(value);
        if(!inserted.is_ok()) { record_release(value); }
        return inserted;
    }

    private T iteration_value(int index) const { return rows.read(index); }

    result::Result<OwnedRecord<T>> get(int index) const {
        int count=rows.size();
        if(index<0) { index+=count; }
        if(index<0 || index>=count) {
            return result::err_with<OwnedRecord<T>>(-1, "record list index is out of bounds");
        }
        using auto output=OwnedRecord<T>();
        output.capture(rows.read(index))?;
        return move(output);
    }

    result::Status set(int index, T value) {
        int count=rows.size();
        if(index<0) { index+=count; }
        if(index<0 || index>=count) { return result::failure_with(-1, "record list index is out of bounds"); }
        if(record_retain(value)!=0) { return result::failure_with(-1, "could not copy the record text"); }
        T previous=rows.read(index);
        auto replaced=rows.set(index,value);
        if(replaced.is_ok()) { record_release(previous); }
        else { record_release(value); }
        return replaced;
    }

    result::Result<TextRecordList<T>> section(int start=0, int stop=9223372036854775807) const {
        int first=slice_boundary(start,rows.size());
        int last=slice_boundary(stop,rows.size());
        using auto output=TextRecordList<T>();
        for(int index=first;index<last;index++) { output.append(rows.read(index))?; }
        return move(output);
    }

    void close() {
        for(int index=0;index<rows.size();index++) {
            T value=rows.read(index);
            record_release(value);
        }
        rows.close();
    }

    void clear() { this.close(); }
};

result::Result<TextRecordList<T>> text_records<T:record>(const T values[]) {
    using auto output=TextRecordList<T>();
    for(auto value in values) { output.append(value)?; }
    return move(output);
}

export result::Result<RecordList<Pair<A,B>>> zip<A:plain,B:plain>(const A left[], const B right[]) {
    int count=len(left);
    if(len(right)<count) { count=len(right); }
    using auto output=RecordList<Pair<A,B>>();
    for(int index=0;index<count;index++) { output.append(pair(left[index],right[index]))?; }
    return move(output);
}

result::Result<TextRecordList<Pair<A,B>>> zip_text_arrays<A:record,B:record>(const A left[], const B right[]) {
    int count=len(left);
    if(len(right)<count) { count=len(right); }
    using auto output=TextRecordList<Pair<A,B>>();
    for(int index=0;index<count;index++) { output.append(pair(left[index],right[index]))?; }
    return move(output);
}

result::Result<RecordList<Pair<A,B>>> zip_lists<A:numeric,B:numeric>(NumberListView<A> left, NumberListView<B> right) {
    int count=left.size();
    if(right.size()<count) { count=right.size(); }
    using auto output=RecordList<Pair<A,B>>();
    for(int index=0;index<count;index++) { output.append(pair(left.get(index)?,right.get(index)?))?; }
    return move(output);
}

int copy_text(text key) {
    text suffix="";
    asm("TJOIN $0 $1\n");
    return EAX;
}

text text_view(int owner) {
    text value;
    asm("TVIEW $0\nMOV $1 EAX\n");
    return value;
}

void free_text(int owner) {
    asm("TCLOSE $0\n");
}

int key_hash(text key) {
    int value=5381;
    for(auto point in key) {
        value=((value*65599)^point)&2147483647;
    }
    return value;
}

// The hash table owns its two buffers. Dict owns the text handles in occupied slots.
class DictTable<T:numeric> {
    private IntBuffer keys;
    private NumberBuffer<T> values;
    private int length;

    result::Status open(int capacity) {
        if(keys.open(capacity)!=0 || values.open(capacity)!=0 ||
           keys.resize(capacity)<0 || values.resize(capacity)<0) {
            return result::failure_with(-1, "could not allocate the dictionary table");
        }
        length=capacity;
        return result::success();
    }

    int capacity() const { return length; }

    int owner_at(int slot) const {
        int owner=0;
        keys.get(slot, &owner);
        return owner;
    }

    int find(text key) const {
        if(length==0) { return -1; }
        int mask=length-1;
        int slot=key_hash(key)&mask;
        int deleted=-1;
        for(int visited=0;visited<length;visited++) {
            int owner=this.owner_at(slot);
            if(owner==0) { return (deleted<0) ? slot : deleted; }
            if(owner<0) {
                if(deleted<0) { deleted=slot; }
            } else if(text_view(owner)==key) {
                return slot;
            }
            slot=(slot+1)&mask;
        }
        return deleted;
    }

    T value_at(int slot) const {
        T value;
        values.get(slot, &value);
        return value;
    }

    bool store(int slot, int owner, T value) {
        return values.set(slot, value)==1 && keys.set(slot, owner)==1;
    }

    bool update(int slot, T value) {
        return values.set(slot, value)==1;
    }

    bool mark_deleted(int slot) {
        return keys.set(slot, -1)==1;
    }

    void close() {
        keys.close();
        values.close();
        length=0;
    }
};

export class Dict<T:numeric> {
    private DictTable<T> table;
    private int count;
    private int used_slots;

    private result::Result<DictTable<T>> rehash(int capacity) {
        using auto next=DictTable<T>();
        next.open(capacity)?;
        for(int slot=0;slot<table.capacity();slot++) {
            int owner=table.owner_at(slot);
            if(owner>0 && !next.store(next.find(text_view(owner)), owner, table.value_at(slot))) {
                return result::err_with<DictTable<T>>(-1, "could not rebuild the dictionary table");
            }
        }
        return move(next);
    }

    private result::Status reserve(int capacity) {
        auto next=this.rehash(capacity)?;
        table.close();
        table=next;
        used_slots=count;
        return result::success();
    }

    int size() const { return count; }

    result::Status set(text key, T value) {
        if(table.capacity()==0) { this.reserve(8)?; }
        int slot=table.find(key);
        int owner=table.owner_at(slot);
        if(owner>0) {
            if(!table.update(slot, value)) { return result::failure_with(-1, "could not update the dictionary"); }
            return result::success();
        }
        int capacity=table.capacity();
        int limit=capacity-capacity/4;
        if(used_slots>=limit) {
            if(count>=limit) { capacity*=2; }
            this.reserve(capacity)?;
            slot=table.find(key);
            owner=table.owner_at(slot);
        }
        int copy=copy_text(key);
        if(copy<=0) { return result::failure_with(-1, "could not copy the dictionary key"); }
        if(!table.store(slot, copy, value)) {
            free_text(copy);
            return result::failure_with(-1, "could not insert the dictionary entry");
        }
        if(owner==0) { used_slots++; }
        count++;
        return result::success();
    }

    option::Option<T> get(text key) const {
        int slot=table.find(key);
        if(slot<0 || table.owner_at(slot)<=0) { return option::none<T>(); }
        return option::some(table.value_at(slot));
    }

    result::Result<T> require(text key) const {
        auto item=this.get(key);
        if(!item.is_some()) { return result::err_with<T>(-1, "dictionary key was not found"); }
        return result::ok(item.value());
    }

    bool contains(text key) const {
        int slot=table.find(key);
        return slot>=0 && table.owner_at(slot)>0;
    }

    bool remove(text key) {
        int slot=table.find(key);
        if(slot<0) { return false; }
        int owner=table.owner_at(slot);
        if(owner<=0 || !table.mark_deleted(slot)) { return false; }
        free_text(owner);
        count--;
        return true;
    }

    result::Result<TextRecordList<text>> keys() const {
        using auto output=TextRecordList<text>();
        for(int slot=0;slot<table.capacity();slot++) {
            int owner=table.owner_at(slot);
            if(owner>0) { output.append(text_view(owner))?; }
        }
        return move(output);
    }

    result::Result<List<T>> values() const {
        using auto output=List<T>();
        for(int slot=0;slot<table.capacity();slot++) {
            if(table.owner_at(slot)>0) { output.append(table.value_at(slot))?; }
        }
        return move(output);
    }

    result::Result<TextRecordList<Pair<text,T>>> items() const {
        using auto output=TextRecordList<Pair<text,T>>();
        for(int slot=0;slot<table.capacity();slot++) {
            int owner=table.owner_at(slot);
            if(owner>0) { output.append(pair<text,T>(text_view(owner),table.value_at(slot)))?; }
        }
        return move(output);
    }

    void visit_values<F>(F visit) {
        for(int slot=0;slot<table.capacity();slot++) {
            if(table.owner_at(slot)>0) { visit(table.value_at(slot)); }
        }
    }

    void close() {
        for(int slot=0;slot<table.capacity();slot++) {
            int owner=table.owner_at(slot);
            if(owner>0) { free_text(owner); }
        }
        table.close();
        count=0;
        used_slots=0;
    }

    void clear() { this.close(); }
};

export result::Result<Dict<T>> dict<T:numeric>(Pair<text,T> entries[]) {
    using auto values=Dict<T>();
    for(auto entry in entries) {
        values.set(entry.first, entry.second)?;
    }
    return move(values);
}

export result::Result<Dict<int>> counter(const text values[]) {
    using auto counts=Dict<int>();
    for(auto word in values) { counts.set(word,counts.get(word).value_or(0)+1)?; }
    return move(counts);
}

void close_list_value(int owner) {
    byte_buffer_call(2,owner,0,0,0);
}

export class ListDict<T:numeric> {
    private Dict<int> handles;

    int size() const { return handles.size(); }
    result::Result<TextRecordList<text>> keys() const { return handles.keys(); }
    bool contains(text key) const { return handles.contains(key); }

    result::Status append(text key, T value) {
        int owner=handles.get(key).value_or(0);
        if(owner>0) {
            if(byte_buffer_call(NUMBER_BUFFER_APPEND,owner,0,&value,1)==1) { return result::success(); }
            return result::failure_with(-1,"could not grow the group");
        }
        T first[1]=[value];
        return this.set(key,first);
    }

    result::Status set(text key, const T values[]) {
        int count=len(values);
        if(count>NUMBER_BUFFER_MAX_ELEMENTS) { return result::failure_with(-1, "list value is too large"); }
        int owner=byte_buffer_call(1,0,0,0,count*8);
        if(owner<=0) { return result::failure_with(-1, "could not allocate the list value"); }
        for(auto value in values) {
            if(byte_buffer_call(NUMBER_BUFFER_APPEND,owner,0,&value,1)!=1) {
                close_list_value(owner);
                return result::failure_with(-1, "could not copy the list value");
            }
        }
        int previous=handles.get(key).value_or(0);
        auto stored=handles.set(key,owner);
        if(stored.is_ok()) {
            if(previous>0) { close_list_value(previous); }
        } else { close_list_value(owner); }
        return stored;
    }

    result::Result<List<T>> require(text key) const {
        int owner=handles.get(key).value_or(0);
        if(owner==0) { return result::err_with<List<T>>(-1, "dictionary key was not found"); }
        using auto output=List<T>();
        int count=byte_buffer_call(3,owner,0,0,0)/8;
        for(int index=0;index<count;index++) {
            T value;
            if(byte_buffer_call(NUMBER_BUFFER_READ,owner,index,&value,1)!=1) {
                return result::err_with<List<T>>(-1, "could not copy the list value");
            }
            output.append(value)?;
        }
        return move(output);
    }

    bool remove(text key) {
        int owner=handles.get(key).value_or(0);
        if(owner==0 || !handles.remove(key)) { return false; }
        close_list_value(owner);
        return true;
    }

    void close() {
        handles.visit_values(&close_list_value);
        handles.close();
    }

    void clear() { this.close(); }
};

export ListDict<T> defaultdict<T:numeric=int>() { return ListDict<T>(); }

bool text_owner_precedes(int left, int right, bool reverse) {
    int order=strings::compare(text_view(left),text_view(right));
    if(reverse) { return order>0; }
    return order<0;
}

export class TextList {
    private List<int> handles;

    int size() const { return handles.size(); }

    result::Result<Dict<int>> counts() const {
        using auto counts=Dict<int>();
        for(int index=0;index<this.size();index++) {
            text word=text_view(handles.get(index).value());
            counts.set(word,counts.get(word).value_or(0)+1)?;
        }
        return move(counts);
    }

    option::Option<int> index(text target,int start=0,int stop=9223372036854775807) const {
        int length=this.size();
        int first=slice_boundary(start,length);
        int last=slice_boundary(stop,length);
        for(int position=first;position<last;position++) {
            auto owner=handles.get(position);
            if(!owner.is_ok()) { return option::none<int>(); }
            if(text_view(owner.value())==target) { return option::some<int>(position); }
        }
        return option::none<int>();
    }

    bool contains(text target) const { return this.index(target).is_some(); }

    int count(text target) const {
        int matches=0;
        int length=this.size();
        for(int position=0;position<length;position++) {
            auto owner=handles.get(position);
            if(owner.is_ok() && text_view(owner.value())==target) { matches++; }
        }
        return matches;
    }

    result::Result<bool> remove(text target) {
        auto found=this.index(target);
        if(!found.is_some()) { return result::ok(false); }
        int owner=handles.pop(found.value())?;
        free_text(owner);
        return result::ok(true);
    }

    result::Result<TextList> section(int start=0, int stop=9223372036854775807) const {
        int length=this.size();
        int first=slice_boundary(start,length);
        int last=slice_boundary(stop,length);
        using auto output=TextList();
        for(int index=first;index<last;index++) { output.append(text_view(handles.get(index).value()))?; }
        return move(output);
    }

    result::Result<TextList> reversed() const {
        using auto output=TextList();
        for(int position=this.size()-1;position>=0;position--) {
            let owner=handles.get(position)?;
            output.append(text_view(owner))?;
        }
        return move(output);
    }

    result::Status reverse() { return handles.reverse(); }

    private result::Result<List<int>> sorted_handles(bool reverse) const {
        return handles.sorted_by(&text_owner_precedes,reverse);
    }

    result::Status sort(bool reverse=false) {
        if(this.size()<2) { return result::success(); }
        // Reorder copied handles first. The texts stay owned by this list.
        auto order=this.sorted_handles(reverse)?;
        handles.close();
        handles=order;
        return result::success();
    }

    result::Result<TextList> sorted(bool reverse=false) const {
        using auto output=this.section()?;
        output.sort(reverse)?;
        return move(output);
    }

    result::Status append(text value) {
        int owner=copy_text(value);
        if(owner<=0) { return result::failure_with(-1, "could not copy the list item"); }
        auto inserted=handles.append(owner);
        if(!inserted.is_ok()) { free_text(owner); }
        return inserted;
    }

    result::Status insert(int index, text value) {
        int owner=copy_text(value);
        if(owner<=0) { return result::failure_with(-1, "could not copy the list item"); }
        auto inserted=handles.insert(index,owner);
        if(!inserted.is_ok()) { free_text(owner); }
        return inserted;
    }

    result::Status extend(const text values[]) {
        int original=this.size();
        for(auto value in values) {
            auto inserted=this.append(value);
            if(!inserted.is_ok()) {
                while(this.size()>original) {
                    auto removed=handles.pop();
                    if(!removed.is_ok()) { return result::failure_with(-1, "could not undo list growth"); }
                    free_text(removed.value());
                }
                return inserted;
            }
        }
        return result::success();
    }

    result::Result<strings::OwnedText> get(int index) const {
        int owner=handles.get(index)?;
        return strings::adopt(copy_text(text_view(owner)));
    }

    private int iteration_value(int index) const {
        return copy_text(text_view(handles.get(index).value()));
    }

    result::Status set(int index, text value) {
        int previous=handles.get(index)?;
        int owner=copy_text(value);
        if(owner<=0) { return result::failure_with(-1, "could not copy the list item"); }
        auto replaced=handles.set(index, owner);
        if(replaced.is_ok()) { free_text(previous); }
        else { free_text(owner); }
        return replaced;
    }

    result::Result<strings::OwnedText> pop(int index=-1) {
        return strings::adopt(handles.pop(index)?);
    }

    result::Result<strings::OwnedText> join(text separator=u8"") const {
        int count=this.size();
        if(count==0) { return strings::concat("",""); }
        if(count==1) { return this.get(0); }
        using auto output=strings::Builder();
        for(int index=0;index<count;index++) {
            if(index>0) { output.append(separator)?; }
            int handle=handles.get(index)?;
            output.append(text_view(handle))?;
        }
        return output.build();
    }

    void close() {
        for(int index=0;index<handles.size();index++) {
            free_text(handles.get(index).value());
        }
        handles.close();
    }

    void clear() { this.close(); }
};

export result::Result<TextList> list(const text values[]) {
    using auto items=TextList();
    items.extend(values)?;
    return move(items);
}

export result::Result<TextList> sorted(const text values[], bool reverse=false) {
    using auto output=list(values)?;
    output.sort(reverse)?;
    return move(output);
}

export result::Result<TextList> split(text source, text separator, int maxsplit=-1) {
    using auto fields=strings::split(source,separator,maxsplit)?;
    using auto items=TextList();
    while(fields.next()?) { items.append(fields.value()?)?; }
    return move(items);
}

/// Split on Unicode whitespace and omit empty fields.
export result::Result<TextList> split(text source,int maxsplit=-1) {
    using auto fields=strings::words(source,maxsplit)?;
    using auto items=TextList();
    while(fields.next()?) { items.append(fields.value()?)?; }
    return move(items);
}

/// Split into lines and optionally retain each line's original ending.
export result::Result<TextList> splitlines(text source,bool keepends=false) {
    using auto fields=strings::lines(source,keepends)?;
    using auto items=TextList();
    while(fields.next()?) { items.append(fields.value()?)?; }
    return move(items);
}

void close_text_group(int buffer) {
    int count=byte_buffer_call(3,buffer,0,0,0)/8;
    for(int index=0;index<count;index++) {
        int owner;
        if(byte_buffer_call(NUMBER_BUFFER_READ,buffer,index,&owner,1)==1) { free_text(owner); }
    }
    close_list_value(buffer);
}

export class TextGroups {
    private Dict<int> buckets;

    int size() const { return buckets.size(); }
    result::Result<TextRecordList<text>> keys() const { return buckets.keys(); }
    bool contains(text key) const { return buckets.contains(key); }

    result::Status append(text key, text value) {
        int owner=copy_text(value);
        if(owner<=0) { return result::failure_with(-1,"could not copy the group item"); }
        int previous=buckets.get(key).value_or(0);
        int buffer=(previous>0)?previous:byte_buffer_call(1,0,0,0,0);
        if(buffer<=0 || byte_buffer_call(NUMBER_BUFFER_APPEND,buffer,0,&owner,1)!=1) {
            if(previous==0 && buffer>0) { close_list_value(buffer); }
            free_text(owner);
            return result::failure_with(-1,"could not grow the text group");
        }
        if(previous==0) {
            auto stored=buckets.set(key,buffer);
            if(!stored.is_ok()) { close_text_group(buffer); }
            return stored;
        }
        return result::success();
    }

    result::Result<TextList> require(text key) const {
        int buffer=buckets.get(key).value_or(0);
        if(buffer==0) { return result::err_with<TextList>(-1,"dictionary key was not found"); }
        using auto output=TextList();
        int count=byte_buffer_call(3,buffer,0,0,0)/8;
        for(int index=0;index<count;index++) {
            int owner;
            if(byte_buffer_call(NUMBER_BUFFER_READ,buffer,index,&owner,1)!=1) {
                return result::err_with<TextList>(-1,"could not copy the text group");
            }
            output.append(text_view(owner))?;
        }
        return move(output);
    }

    bool remove(text key) {
        int buffer=buckets.get(key).value_or(0);
        if(buffer==0 || !buckets.remove(key)) { return false; }
        close_text_group(buffer);
        return true;
    }

    void close() {
        buckets.visit_values(&close_text_group);
        buckets.close();
    }

    void clear() { this.close(); }
};

export TextGroups text_groups() { return TextGroups(); }

export class TextDict {
    private Dict<int> handles;

    int size() const { return handles.size(); }

    result::Result<TextRecordList<text>> keys() const { return handles.keys(); }

    result::Result<TextList> values() const {
        using auto owners=handles.values()?;
        using auto output=TextList();
        for(auto owner in owners) { output.append(text_view(owner))?; }
        return move(output);
    }

    result::Result<TextRecordList<Pair<text,text>>> items() const {
        using auto entries=handles.items()?;
        using auto output=TextRecordList<Pair<text,text>>();
        for(int index=0;index<entries.size();index++) {
            using auto saved=entries.get(index)?;
            auto entry=saved.view();
            output.append(pair<text,text>(entry.first,text_view(entry.second)))?;
        }
        return move(output);
    }

    result::Status set(text key, text value) {
        int previous=handles.get(key).value_or(0);
        int owner=copy_text(value);
        if(owner<=0) { return result::failure_with(-1, "could not copy the dictionary value"); }
        auto stored=handles.set(key, owner);
        if(stored.is_ok()) {
            if(previous>0) { free_text(previous); }
        } else { free_text(owner); }
        return stored;
    }

    result::Result<strings::OptionalText> get(text key) const {
        int owner=handles.get(key).value_or(0);
        if(owner==0) { return strings::adopt_optional(0); }
        return strings::adopt_optional(copy_text(text_view(owner)));
    }

    result::Result<strings::OwnedText> require(text key) const {
        int owner=handles.get(key).value_or(0);
        if(owner==0) { return result::err_with<strings::OwnedText>(-1, "dictionary key was not found"); }
        return strings::adopt(copy_text(text_view(owner)));
    }

    bool contains(text key) const { return handles.contains(key); }

    bool remove(text key) {
        int owner=handles.get(key).value_or(0);
        if(owner==0 || !handles.remove(key)) { return false; }
        free_text(owner);
        return true;
    }

    void close() {
        handles.visit_values(&free_text);
        handles.close();
    }

    void clear() { this.close(); }
};

export result::Result<TextDict> dict(Pair<text,text> entries[]) {
    using auto values=TextDict();
    for(auto entry in entries) { values.set(entry.first, entry.second)?; }
    return move(values);
}
