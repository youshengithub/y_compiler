#include <file.y>
#include <path_rules.y>
import std.bytes as bytes;
import std.result as result;
import std.text as strings;
import std.collections as collections;

#define FILE_DEFAULT_READ_LIMIT 16777216

// A slice supplies the address and count that the filesystem host uses.
int open_path(const int path[], int mode) {
    asm("HOST file_open\n");
    return EAX;
}

int open_utf8(text path, int mode) {
    asm("HOST file_open_text\n");
    return EAX;
}

int read_into(int handle, int buffer[]) {
    asm("HOST file_read\n");
    return EAX;
}

int read_owned_line(int handle, int maximum) {
    asm("HOST file_read_line_text\n");
    return EAX;
}

int write_utf8(int handle, text value) {
    asm("HOST file_write_utf8\n");
    return EAX;
}

int publish_text(text path, text value) {
    asm("HOST file_write_atomic_text\n");
    return EAX;
}

int publish_bytes(text path, bytes::Span value) {
    asm("HOST file_write_atomic_bytes\n");
    return EAX;
}

int open_directory_utf8(text path) {
    asm("HOST directory_open_text\n");
    return EAX;
}

int read_directory_name(int handle, ref int kind) {
    asm("HOST directory_read_text\n");
    return EAX;
}

int filesystem_platform() {
    asm("HOST host_platform\n");
    return EAX;
}

int inspect_text_path(text path, int fields[3]) {
    asm("HOST file_info_text\n");
    return EAX;
}

export class PathInfo {
    private int kind;
    private int bytes;
    private int modified;

    void init(int type, int size, int timestamp) {
        kind=type;
        bytes=size;
        modified=timestamp;
    }

    bool exists() const { return kind!=PATH_MISSING; }
    bool is_file() const { return kind==PATH_FILE; }
    bool is_dir() const { return kind==PATH_DIRECTORY; }
    bool is_other() const { return kind==PATH_OTHER; }
    int size() const { return bytes; }
    int modified_millis() const { return modified; }
};

export result::Result<PathInfo> info(text path) {
    int fields[3];
    auto state=inspect_text_path(path,fields);
    if(state<0) { return result::err_with<PathInfo>(state, "could not read path information"); }
    if(state==0) { return result::ok<PathInfo>(PathInfo(PATH_MISSING,0,0)); }
    return result::ok(PathInfo(fields[0],fields[1],fields[2]));
}

export result::Result<bool> exists(text path) {
    auto state=info(path)?;
    return result::ok(state.exists());
}

int unlink_utf8(text path) {
    asm("HOST file_unlink_text\n");
    return EAX;
}

int replace_utf8(text source,text destination) {
    asm("HOST file_replace_text\n");
    return EAX;
}

/// Remove a file path. An absent file is an error unless missing_ok is true.
export result::Status unlink(text path,bool missing_ok=false) {
    int status=unlink_utf8(path);
    if(status==0 || (status==-2 && missing_ok)) { return result::success(); }
    if(status==-2) { return result::failure_with(status,"file does not exist"); }
    return result::failure_with(status,"could not remove the file");
}

/// Move source to destination, replacing the destination when the filesystem permits it.
export result::Status replace(text source,text destination) {
    if(replace_utf8(source,destination)<0) {
        return result::failure_with(-1,"could not replace the path");
    }
    return result::success();
}

bool windows_device_basename(text name) {
    int prefix[7];
    int count=0;
    bool padding=false;
    for(auto point in name) {
        if(point=='.') { break; }
        if(point==' ') {
            padding=true;
            continue;
        }
        if(padding || count==len(prefix)) { return false; }
        if(point>='a' && point<='z') { point-=32; }
        prefix[count]=point;
        count++;
    }
    if(count==3) {
        return (prefix[0]=='C' && prefix[1]=='O' && prefix[2]=='N')
            || (prefix[0]=='P' && prefix[1]=='R' && prefix[2]=='N')
            || (prefix[0]=='A' && prefix[1]=='U' && prefix[2]=='X')
            || (prefix[0]=='N' && prefix[1]=='U' && prefix[2]=='L');
    }
    if(count==6 || count==7) {
        if(prefix[0]!='C' || prefix[1]!='O' || prefix[2]!='N' || prefix[count-1]!='$') { return false; }
        if(count==6) { return prefix[3]=='I' && prefix[4]=='N'; }
        return prefix[3]=='O' && prefix[4]=='U' && prefix[5]=='T';
    }
    if(count!=4) { return false; }
    bool numbered=(prefix[0]=='C' && prefix[1]=='O' && prefix[2]=='M')
                  || (prefix[0]=='L' && prefix[1]=='P' && prefix[2]=='T');
    int digit=prefix[3];
    // Win32 also reserves the three ISO-8859-1 superscript digits.
    return numbered && ((digit>='1' && digit<='9') || digit==185 || digit==178 || digit==179);
}

export result::Result<strings::OwnedText> child_path(text parent, text name) {
    if(name==u8"" || name==u8"." || name==u8"..") {
        return result::err_with<strings::OwnedText>(-1, "child path needs a single file or directory name");
    }
    int windows=(filesystem_platform()==1)?1:0;
    bool normal_windows=windows==1 && !strings::starts_with(parent,u8"\\\\?\\");
    int tail=0;
    for(auto point in name) {
        if(path_rules::valid_point(point,windows)==0) {
            return result::err_with<strings::OwnedText>(-1, "child path needs a single file or directory name");
        }
        if(normal_windows && (point<32 || point=='<' || point=='>' || point==34
                              || point=='|' || point=='?' || point=='*')) {
            return result::err_with<strings::OwnedText>(-1, "child name contains a character reserved by Windows");
        }
        tail=point;
    }
    if(normal_windows && (tail==' ' || tail=='.' || windows_device_basename(name))) {
        return result::err_with<strings::OwnedText>(-1, "child name is reserved or normalized by Windows");
    }
    int first=0;
    int last=0;
    for(auto index,auto point in parent) {
        if(point==0) {
            return result::err_with<strings::OwnedText>(-1, "parent path contains a zero character");
        }
        if(index==0) { first=point; }
        last=point;
    }
    if(path_rules::needs_separator(first,last,len(parent),windows)==0) {
        return strings::concat(parent,name);
    }
    text separator=(windows==1)?u8"\\":u8"/";
    return strings::format(u8"{}{}{}",parent,separator,name);
}

int windows_drive_end(text path) {
    if(len(path)<2) { return 0; }
    int prefix[8];
    for(auto index,auto point in path) {
        if(index>=8) { break; }
        prefix[index]=point;
    }
    if(path_rules::drive(prefix[0],prefix[1])==1) { return 2; }
    if(path_rules::separator(prefix[0],1)==0 || path_rules::separator(prefix[1],1)==0) { return 0; }

    // Extended UNC paths have two more components before the server and share.
    int start=2;
    if(len(path)>=8 && prefix[2]=='?' && path_rules::separator(prefix[3],1)==1 &&
            (prefix[4]=='U' || prefix[4]=='u') && (prefix[5]=='N' || prefix[5]=='n') &&
            (prefix[6]=='C' || prefix[6]=='c') && path_rules::separator(prefix[7],1)==1) {
        start=8;
    }
    int separators=0;
    for(auto index,auto point in path) {
        if(index>=start && path_rules::separator(point,1)==1) {
            separators+=1;
            if(separators==2) { return index; }
        }
    }
    return len(path);
}

export class PathParts {
    private text source;
    private int parent_end;
    private int name_start;
    private int name_end;
    private int suffix_start;

    void init(text path, int parent_size, int first, int end, int suffix) {
        source=path;
        parent_end=parent_size;
        name_start=first;
        name_end=end;
        suffix_start=suffix;
    }

    result::Result<strings::OwnedText> parent() const {
        return strings::slice(source,0,parent_end);
    }

    result::Result<strings::OwnedText> name() const {
        return strings::slice(source,name_start,name_end-name_start);
    }

    result::Result<strings::OwnedText> stem() const {
        return strings::slice(source,name_start,suffix_start-name_start);
    }

    result::Result<strings::OwnedText> suffix() const {
        return strings::slice(source,suffix_start,name_end-suffix_start);
    }

    result::Result<strings::OwnedText> with_name(text replacement) const {
        if(name_start==name_end) {
            return result::err_with<strings::OwnedText>(-1,"path has no name to replace");
        }
        using auto directory=this.parent()?;
        return child_path(directory.view(),replacement);
    }

    result::Result<strings::OwnedText> with_suffix(text extension) const {
        int length=len(extension);
        if(length!=0 && (length<2 || extension[0]!=".")) {
            return result::err_with<strings::OwnedText>(-1,"suffix must be empty or begin with a dot");
        }
        using auto base=this.stem()?;
        using auto replacement=strings::concat(base.view(),extension)?;
        return this.with_name(replacement.view());
    }
};

export borrow(path) result::Result<PathParts> path_parts(text path) {
    int windows=(filesystem_platform()==1)?1:0;
    int drive=(windows==1)?windows_drive_end(path):0;
    int parent_end=drive;
    int root_end=drive;
    int name_start=drive;
    int name_end=drive;
    int suffix=-1;
    bool found_name=false;
    bool inside_name=false;
    bool found_nondot=false;
    for(auto index,auto point in path) {
        if(point==0) { return result::err_with<PathParts>(-1, "path contains a zero character"); }
        if(index<drive) { continue; }
        if(path_rules::separator(point,windows)==1) {
            if(!found_name) { root_end=index+1; }
            inside_name=false;
            continue;
        }
        if(!inside_name) {
            parent_end=(found_name)?name_end:root_end;
            name_start=index;
            suffix=-1;
            found_nondot=false;
            found_name=true;
            inside_name=true;
        }
        name_end=index+1;
        if(point!='.') {
            found_nondot=true;
        } else if(found_nondot) {
            suffix=index;
        }
    }
    if(!found_name) { return result::ok<PathParts>(PathParts(path,root_end,root_end,root_end,root_end)); }
    if(suffix<0) { suffix=name_end; }
    return result::ok(PathParts(path,parent_end,name_start,name_end,suffix));
}

export class DirectoryReader {
    private int handle;
    private int kind;
    private bool ended;
    private strings::OwnedText current;

    void init(int value) {
        handle=value;
        kind=0;
        ended=false;
    }

    result::Result<bool> next() {
        if(handle<=0) { return result::err_with<bool>(-1, "directory reader is closed"); }
        current.close();
        kind=0;
        if(ended) { return result::ok(false); }
        int entry_kind;
        auto owner=read_directory_name(handle, &entry_kind);
        if(owner<0) {
            if(owner==-2) { return result::err_with<bool>(owner, "directory entry name is not valid Unicode"); }
            if(owner==-3) { return result::err_with<bool>(owner, "could not copy directory entry name"); }
            return result::err_with<bool>(owner, "could not read the directory");
        }
        if(owner==0) {
            ended=true;
            return result::ok(false);
        }
        current=strings::adopt(owner)?;
        kind=entry_kind;
        return result::ok(true);
    }

    borrow result::Result<text> name() const {
        if(kind==0) { return result::err_with<text>(-1, "directory reader has no current entry"); }
        return result::ok(current.view());
    }

    bool is_file() const {
        return kind==1;
    }

    bool is_dir() const {
        return kind==2;
    }

    void close() {
        current.close();
        kind=0;
        if(handle>0) {
            directory_close(handle);
            handle=0;
        }
    }
};

export result::Result<DirectoryReader> open_dir(text path) {
    auto handle=open_directory_utf8(path);
    if(handle<0) { return result::err_with<DirectoryReader>(handle, "could not open the directory"); }
    return result::ok<DirectoryReader>(DirectoryReader(handle));
}

int create_directory_utf8(text path) {
    asm("HOST directory_create_text\n");
    return EAX;
}

result::Status directory_created(int status,bool exist_ok) {
    if(status>0 || (status==0 && exist_ok)) { return result::success(); }
    if(status==0) { return result::failure_with(-4,"directory already exists"); }
    if(status==-2) { return result::failure_with(status,"path already names a different entry"); }
    if(status==-3) { return result::failure_with(status,"parent directory does not exist"); }
    return result::failure_with(status,"could not create directory");
}

/// Create a directory, with optional parent creation and acceptance of an existing directory.
export result::Status mkdir(text path,bool parents=false,bool exist_ok=false) {
    int status=create_directory_utf8(path);
    if(status!=(-3) || !parents) { return directory_created(status,exist_ok); }

    using auto missing=collections::TextList();
    missing.append(path)?;
    while(true) {
        using auto child=missing.get(-1)?;
        auto parts=path_parts(child.view())?;
        using auto parent=parts.parent()?;
        text prefix=parent.view();
        if(len(prefix)==0 || prefix==child.view()) { return directory_created(-3,false); }
        status=create_directory_utf8(prefix);
        if(status>=0) { break; }
        if(status!=(-3)) { return directory_created(status,true); }
        missing.append(prefix)?;
    }

    while(missing.size()>0) {
        using auto directory=missing.pop()?;
        status=create_directory_utf8(directory.view());
        directory_created(status,missing.size()>0 || exist_ok)?;
    }
    return result::success();
}

export class Reader {
    private int handle;

    void init(int value) {
        handle=value;
    }

    /// Return the current byte offset within the file.
    result::Result<int> position() const {
        auto offset=file_seek(handle,0,SEEK_CURRENT);
        if(offset<0) { return result::err_with<int>(offset, "could not read the file position"); }
        return result::ok(offset);
    }

    /// Move by byte offset relative to the start, current position, or end (0, 1, 2).
    result::Result<int> seek(int offset, int origin=SEEK_START) {
        if(origin<SEEK_START || origin>SEEK_END) {
            return result::err_with<int>(-1, "file seek origin must be 0, 1, or 2");
        }
        auto position=file_seek(handle,offset,origin);
        if(position<0) { return result::err_with<int>(position, "could not change the file position"); }
        return result::ok(position);
    }

    result::Result<int> read(int buffer[]) {
        auto count=read_into(handle, buffer);
        if(count<0) { return result::err_with<int>(count, "could not read the file"); }
        return result::ok(count);
    }

    result::Result<int> read(bytes::Span destination) {
        return destination.read_from_file(handle);
    }

    result::Result<int> read_bytes(bytes::Span destination) {
        return this.read(destination);
    }

    result::Result<strings::OptionalText> read_line(int maximum=FILE_DEFAULT_READ_LIMIT) {
        if(maximum<0 || maximum>bytes::max_size()) {
            return result::err_with<strings::OptionalText>(-1, "invalid line byte limit");
        }
        auto owner=read_owned_line(handle,maximum);
        if(owner==-2) {
            return result::err_with<strings::OptionalText>(owner, "file line exceeds the requested byte limit");
        }
        if(owner==-3) {
            return result::err_with<strings::OptionalText>(owner, "file line is not valid UTF-8");
        }
        if(owner==-4) {
            return result::err_with<strings::OptionalText>(owner, "could not copy the file line");
        }
        if(owner==-5) {
            return result::err_with<strings::OptionalText>(owner, "could not restore the file position");
        }
        if(owner<0) {
            return result::err_with<strings::OptionalText>(owner, "could not read the file line");
        }
        return strings::adopt_optional(owner);
    }

    result::Result<bytes::Buffer> read_all(int maximum=FILE_DEFAULT_READ_LIMIT) {
        if(maximum<0 || maximum>bytes::max_size()) {
            return result::err_with<bytes::Buffer>(-1, "invalid maximum file size");
        }
        int chunk=8192;
        if(maximum<chunk) { chunk=maximum; }
        using auto data=bytes::with_capacity(chunk)?;
        while(data.size()<maximum) {
            int request=maximum-data.size();
            if(request>chunk) { request=chunk; }
            if(data.append_from_file(handle, request)?==0) { return move(data); }
        }
        int beyond[1];
        if(this.read(beyond)?!=0) {
            if(file_seek(handle, -1, SEEK_CURRENT)<0) {
                return result::err_with<bytes::Buffer>(-1, "could not restore the position after reading past the file limit");
            }
            return result::err_with<bytes::Buffer>(-1, "file exceeds the requested byte limit");
        }
        return move(data);
    }

    result::Result<int> crc32() {
        using auto buffer=bytes::allocate(8192)?;
        auto span=buffer.view();
        int state=4294967295;
        int count;
        do {
            count=this.read(span)?;
            state=span.update_crc32(state, count)?;
        } while(count!=0);
        return result::ok(state^4294967295);
    }

    void close() {
        if(handle>0) {
            file_close(handle);
            handle=0;
        }
    }
};

export class Writer {
    private int handle;

    void init(int value) {
        handle=value;
    }

    result::Status write(bytes::Span data) {
        return data.write_to_file(handle);
    }

    result::Status write(text value) {
        if(write_utf8(handle, value)<0) { return result::failure_with(-1, "could not write UTF-8 text"); }
        return result::success();
    }

    result::Status write_bytes(bytes::Span data) {
        return this.write(data);
    }

    result::Status write_text(text value) {
        return this.write(value);
    }

    result::Status flush() {
        if(file_flush(handle)<0) { return result::failure_with(-1, "could not flush the file"); }
        return result::success();
    }

    result::Status finish() {
        if(handle>0) {
            int writer=handle;
            handle=0;
            if(file_close(writer)<0) { return result::failure_with(-1, "could not finish the file"); }
        }
        return result::success();
    }

    void close() {
        this.finish();
    }
};

export result::Result<Reader> open(const int path[]) {
    auto size=len(path);
    if(size>0 && path[size-1]==0) { size--; }
    auto handle=open_path(slice(path, 0, size), FILE_READ_REGULAR);
    if(handle<0) { return result::err_with<Reader>(handle, "could not open the file"); }
    return result::ok<Reader>(Reader(handle));
}

export result::Result<Reader> open(text path) {
    auto handle=open_utf8(path, FILE_READ_REGULAR);
    if(handle<0) { return result::err_with<Reader>(handle, "could not open the file"); }
    return result::ok(Reader(handle));
}

export result::Result<Reader> open_text(text path) {
    return open(path);
}

export result::Result<bytes::Buffer> read_bytes(text path, int maximum=FILE_DEFAULT_READ_LIMIT) {
    using auto file=open(path)?;
    return file.read_all(maximum);
}

export result::Result<strings::OwnedText> read_text(text path, int maximum=FILE_DEFAULT_READ_LIMIT) {
    using auto data=read_bytes(path, maximum)?;
    return strings::from_utf8(data.view());
}

/// Read the file as an owned list of Unicode lines.
export result::Result<collections::TextList> read_lines(text path,bool keepends=false,
                                                       int maximum=FILE_DEFAULT_READ_LIMIT) {
    using auto source=read_text(path,maximum)?;
    return collections::splitlines(source.view(),keepends);
}

export result::Status write_text(text path, text value) {
    if(publish_text(path, value)<0) { return result::failure_with(-1, "could not replace the file"); }
    return result::success();
}

export result::Status write_bytes(text path, bytes::Span value) {
    if(publish_bytes(path, value)<0) { return result::failure_with(-1, "could not replace the file"); }
    return result::success();
}

/// Atomically publish an array or slice of text with an ending after every line.
export result::Status write_lines(text path,const text lines[],text ending=u8"\n") {
    using auto output=bytes::with_capacity(0)?;
    for(auto line in lines) {
        output.append_text(line)?;
        output.append_text(ending)?;
    }
    return write_bytes(path,output.view());
}

result::Result<Writer> writer(text path, int mode) {
    auto handle=open_utf8(path, mode);
    if(handle<0) { return result::err_with<Writer>(handle, "could not open the output file"); }
    return result::ok<Writer>(Writer(handle));
}

export result::Result<Writer> create(text path) {
    return writer(path, FILE_CREATE_NEW);
}

export result::Result<Writer> open_write(text path) {
    return writer(path, FILE_WRITE);
}

/// Open or create a file and write at its end.
export result::Result<Writer> open_append(text path) {
    return writer(path, FILE_APPEND);
}

export result::Status append_text(text path, text value) {
    using auto file=open_append(path)?;
    file.write_text(value)?;
    return file.finish();
}

export result::Status append_bytes(text path, bytes::Span value) {
    using auto file=open_append(path)?;
    file.write_bytes(value)?;
    return file.finish();
}

export result::Result<int> crc32(const int path[]) {
    using auto file=open(path)?;
    return file.crc32();
}

int directory_name_point(text name,int position,ref int following) {
    asm("TSTEP $0 $1\nMOV @2 EBX\n");
    return EAX;
}

// Match Unicode code points, keeping byte offsets for a '*' retry.
bool glob_matches(text name,const int pattern[]) {
    int item=0;
    int rule=0;
    int star=-1;
    int retry=0;
    int length=byte_len(name);
    while(item<length) {
        int symbol=(rule<len(pattern))?pattern[rule]:-1;
        if(symbol=='*') {
            star=rule;
            retry=item;
            rule++;
            continue;
        }
        int following;
        let point=directory_name_point(name,item,&following);
        if(symbol=='?' || symbol==point) {
            item=following;
            rule++;
        } elif(star>=0) {
            if(retry==item) { retry=following; }
            else { directory_name_point(name,retry,&retry); }
            item=retry;
            rule=star+1;
        } else {
            return false;
        }
    }
    while(rule<len(pattern) && pattern[rule]=='*') { rule++; }
    return rule==len(pattern);
}

result::Result<int> read_glob_pattern(text pattern,int codepoints[]) {
    int size=len(pattern);
    if(size<1 || size>len(codepoints)) {
        return result::err_with<int>(-1,"glob needs a pattern of 1 to 512 characters");
    }
    int windows=(filesystem_platform()==1)?1:0;
    for(auto index,auto point in pattern) {
        if(point==0 || path_rules::separator(point,windows)==1) {
            return result::err_with<int>(-1,"glob pattern must match a single path name");
        }
        codepoints[index]=point;
    }
    return result::ok<int>(size);
}

class GlobSearch {
    private collections::TextList matches;
    private collections::TextList pending;
    private collections::List<int> depths;

    private result::Status scan(text directory,const int pattern[],int remaining) {
        using auto reader=open_dir(directory)?;
        while(reader.next()?) {
            text name=reader.name()?;
            if(name==u8"." || name==u8"..") { continue; }
            bool descend=remaining!=0 && reader.is_dir();
            bool matches_name=glob_matches(name,pattern);
            if(descend || matches_name) {
                using auto child=child_path(directory,name)?;
                if(matches_name) { matches.append(child.view())?; }
                if(descend) {
                    pending.append(child.view())?;
                    let next_depth=(remaining<0)?(-1):(remaining-1);
                    depths.append(next_depth)?;
                }
            }
        }
        return result::success();
    }

    result::Result<collections::TextList> collect(text directory,const int pattern[],int max_depth) {
        this.scan(directory,pattern,max_depth)?;
        while(pending.size()>0) {
            using auto child=pending.pop()?;
            let depth=depths.pop()?;
            // A queued directory may have disappeared or been replaced since it was read.
            auto details=info(child.view())?;
            if(details.is_dir()) { this.scan(child.view(),pattern,depth)?; }
        }
        auto collected=matches;
        matches=collections::TextList();
        return result::ok<collections::TextList>(collected);
    }

    void close() { matches.close(); pending.close(); depths.close(); }
};

result::Result<collections::TextList> collect_glob(text directory,text pattern,int max_depth) {
    if(max_depth<(-1)) {
        return result::err_with<collections::TextList>(-1,"glob depth must be -1 or nonnegative");
    }
    int codepoints[512];
    let size=read_glob_pattern(pattern,codepoints[:])?;
    using auto search=GlobSearch();
    return search.collect(directory,codepoints[:size],max_depth);
}

export class Path {
    private strings::OwnedText spelling;

    void init(strings::OwnedText value) { spelling=value; }
    borrow text view() const { return spelling.view(); }
    void close() { spelling.close(); }

    result::Result<Path> join(text name) const {
        auto joined=child_path(this.view(),name)?;
        return result::ok<Path>(Path(joined));
    }

    result::Result<Path> parent() const {
        auto parts=path_parts(this.view())?;
        using auto directory=parts.parent()?;
        if(len(directory.view())==0) { return path("."); }
        return path(directory.view());
    }

    result::Result<strings::OwnedText> name() const {
        auto parts=path_parts(this.view())?;
        return parts.name();
    }

    result::Result<strings::OwnedText> stem() const {
        auto parts=path_parts(this.view())?;
        return parts.stem();
    }

    result::Result<strings::OwnedText> suffix() const {
        auto parts=path_parts(this.view())?;
        return parts.suffix();
    }

    result::Result<Path> with_name(text replacement) const {
        auto parts=path_parts(this.view())?;
        auto name=parts.with_name(replacement)?;
        return result::ok(Path(name));
    }

    result::Result<Path> with_suffix(text extension) const {
        auto parts=path_parts(this.view())?;
        auto name=parts.with_suffix(extension)?;
        return result::ok(Path(name));
    }

    result::Result<PathInfo> stat() const { return info(this.view()); }
    result::Result<bool> exists() const { return exists(this.view()); }
    result::Result<bool> is_file() const {
        auto details=info(this.view())?;
        return result::ok(details.is_file());
    }
    result::Result<bool> is_dir() const {
        auto details=info(this.view())?;
        return result::ok(details.is_dir());
    }

    result::Result<Reader> open() const { return open_text(this.view()); }
    result::Result<strings::OwnedText> read_text(int maximum=FILE_DEFAULT_READ_LIMIT) const {
        return read_text(this.view(),maximum);
    }

    result::Result<bytes::Buffer> read_bytes(int maximum=FILE_DEFAULT_READ_LIMIT) const {
        return read_bytes(this.view(),maximum);
    }

    result::Result<collections::TextList> read_lines(bool keepends=false,int maximum=FILE_DEFAULT_READ_LIMIT) const {
        return read_lines(this.view(),keepends,maximum);
    }

    result::Status write_text(text value) const { return write_text(this.view(),value); }
    result::Status write_bytes(bytes::Span value) const { return write_bytes(this.view(),value); }
    result::Status write_lines(const text lines[],text ending=u8"\n") const {
        return write_lines(this.view(),lines,ending);
    }
    result::Status append_text(text value) const { return append_text(this.view(),value); }
    result::Status append_bytes(bytes::Span value) const { return append_bytes(this.view(),value); }
    result::Status unlink(bool missing_ok=false) const { return unlink(this.view(),missing_ok); }
    result::Result<Path> replace(text target) const {
        using auto destination=path(target)?;
        replace(this.view(),destination.view())?;
        return move(destination);
    }

    result::Status mkdir(bool parents=false,bool exist_ok=false) const {
        return mkdir(this.view(),parents,exist_ok);
    }

    result::Result<collections::TextList> glob(text pattern) const {
        text directory=(len(this.view())==0)?u8".":this.view();
        return collect_glob(directory,pattern,0);
    }

    /// Match names starting here and descending into real directories.
    result::Result<collections::TextList> rglob(text pattern,int max_depth=-1) const {
        text directory=(len(this.view())==0)?u8".":this.view();
        return collect_glob(directory,pattern,max_depth);
    }
};

export result::Result<Path> path(text value) {
    for(auto point in value) {
        if(point==0) { return result::err_with<Path>(-1,"path contains a zero character"); }
    }
    auto spelling=strings::concat(value,"")?;
    return result::ok(Path(spelling));
}

int cwd_handle() {
    asm("HOST working_directory_text\n");
    return EAX;
}

/// Capture the process working directory as an owned Unicode path.
export result::Result<Path> cwd() {
    int owner=cwd_handle();
    if(owner==-2) { return result::err_with<Path>(owner,"working directory is not valid Unicode"); }
    if(owner<0) { return result::err_with<Path>(owner,"could not read the working directory"); }
    auto spelling=strings::adopt(owner)?;
    return result::ok(Path(spelling));
}
