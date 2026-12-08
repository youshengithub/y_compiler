#include <number_buffer.y>
import std.collections as collections;
import std.result as result;

class Slot {
    int index;
    bool found;
    bool vacant;
};

class IntegerTable {
    private NumberBuffer<int> cells;
    private int slots;

    int capacity() const { return slots; }

    result::Status open(int capacity) {
        if(capacity<1 || capacity>NUMBER_BUFFER_MAX_ELEMENTS/2
           || cells.open(capacity*2)!=0 || cells.resize(capacity*2)!=0) {
            return result::failure_with(-1, "could not allocate the integer set table");
        }
        slots=capacity;
        return result::success();
    }

    Slot probe(int value) const {
        Slot answer;
        answer.index=-1;
        if(slots==0) { return answer; }
        int mask=slots-1;
        int position=(value^(value/65536)^(value/4294967296))&mask;
        int deleted=-1;
        int pair[2];
        for(int offset=0;offset<slots;offset++) {
            if(cells.read(position*2,pair)!=2) { return answer; }
            if(pair[0]==0) {
                answer.index=(deleted<0)?position:deleted;
                answer.vacant=deleted<0;
                return answer;
            }
            if(pair[0]<0) {
                if(deleted<0) { deleted=position; }
            } else if(pair[1]==value) {
                answer.index=position;
                answer.found=true;
                return answer;
            }
            position=(position+1)&mask;
        }
        answer.index=deleted;
        return answer;
    }

    int record(int slot,int entry[]) const {
        return cells.read(slot*2,entry,2);
    }

    bool insert(int slot,int value) {
        int pair[2]=[1,value];
        return cells.write(slot*2,pair)==2;
    }

    bool remove(int slot) { return cells.set(slot*2,-1)==1; }

    void close() {
        cells.close();
        slots=0;
    }
};

/// An owning set of distinct signed integers.
export class IntSet {
    private IntegerTable table;
    private int count;
    private int used;

    private result::Result<IntegerTable> rebuild(int capacity) {
        using auto replacement=IntegerTable();
        replacement.open(capacity)?;
        int entry[2];
        for(int index=0;index<table.capacity();index++) {
            if(table.record(index,entry)!=2) {
                return result::err_with<IntegerTable>(-1, "could not read the integer set");
            }
            if(entry[0]==1) {
                auto target=replacement.probe(entry[1]);
                if(target.index<0 || !replacement.insert(target.index,entry[1])) {
                    return result::err_with<IntegerTable>(-1, "could not rebuild the integer set");
                }
            }
        }
        return move(replacement);
    }

    private result::Status reserve(int capacity) {
        auto replacement=this.rebuild(capacity)?;
        table.close();
        table=replacement;
        used=count;
        return result::success();
    }

    int size() const { return count; }

    bool contains(int value) const {
        return table.probe(value).found;
    }

    result::Result<bool> add(int value) {
        if(table.capacity()==0) { this.reserve(8)?; }
        auto target=table.probe(value);
        if(target.found) { return result::ok(false); }
        if(target.index<0) { return result::err_with<bool>(-1, "could not locate an integer set slot"); }
        int capacity=table.capacity();
        if((used+1)*4>capacity*3) {
            int next=((count+1)*4>capacity*3)?capacity*2:capacity;
            this.reserve(next)?;
            target=table.probe(value);
        }
        if(target.index<0 || !table.insert(target.index,value)) {
            return result::err_with<bool>(-1, "could not add to the integer set");
        }
        if(target.vacant) { used++; }
        count++;
        return result::ok(true);
    }

    bool remove(int value) {
        auto target=table.probe(value);
        if(!target.found || !table.remove(target.index)) { return false; }
        count--;
        return true;
    }

    result::Result<collections::List<int>> values() const {
        using auto output=collections::List<int>();
        int entry[2];
        for(int index=0;index<table.capacity();index++) {
            if(table.record(index,entry)!=2) {
                return result::err_with<collections::List<int>>(-1, "could not read the integer set");
            }
            if(entry[0]==1) { output.append(entry[1])?; }
        }
        return move(output);
    }

    void clear() {
        table.close();
        count=0;
        used=0;
    }

    void close() { this.clear(); }
};

/// An owning set of distinct Unicode text values.
export class TextSet {
    private collections::Dict<int> members;

    int size() const { return members.size(); }

    bool contains(text value) const { return members.contains(value); }

    result::Result<bool> add(text value) {
        if(members.contains(value)) { return result::ok(false); }
        members.set(value,1)?;
        return result::ok(true);
    }

    bool remove(text value) { return members.remove(value); }

    result::Result<collections::TextRecordList<text>> values() const { return members.keys(); }

    void clear() { members.clear(); }

    void close() { this.clear(); }
};

/// Copy distinct integers from an array or slice.
export result::Result<IntSet> set(const int values[]) {
    using auto output=IntSet();
    for(auto value in values) { discard output.add(value)?; }
    return move(output);
}

/// Copy distinct text from an array or slice.
export result::Result<TextSet> set(const text values[]) {
    using auto output=TextSet();
    for(auto value in values) { discard output.add(value)?; }
    return move(output);
}
