#include <utc_time.y>
import std.bytes as bytes;
import std.result as result;

#embed ZoneTable "zoneinfo.dat"
#define ZONE_START -2208988800000
#define ZONE_END 4133980800000
#define ZONE_INDEX_WIDTH 56
#define ZONE_NAME_WIDTH 48
#define ZONE_ENTRY_WIDTH 13

/// A local civil time derived from a UTC instant.
export class ZonedDateTime {
    UtcDateTime local;
    int offset_seconds;
    bool daylight;
    int unix_millis;
};

result::Result<int> read_number(bytes::Span table, int offset, int width, bool signed_value=false) {
    int value=0;
    for(int index=width-1;index>=0;index--) {
        int byte=table.get(offset+index)?;
        if(index==width-1 && signed_value && byte>=128) { byte-=256; }
        value=value*256+byte;
    }
    return result::ok(value);
}

result::Result<int> compare_zone(bytes::Span table, int offset, text name) {
    for(auto index,auto point in name) {
        if(index>=ZONE_NAME_WIDTH) { return result::ok(1); }
        int expected=table.get(offset+index)?;
        if(point<expected) { return result::ok(-1); }
        if(point>expected) { return result::ok(1); }
    }
    if(len(name)==ZONE_NAME_WIDTH) { return result::ok(0); }
    if(table.get(offset+len(name))?!=0) { return result::ok(-1); }
    return result::ok(0);
}

result::Result<int> find_zone(bytes::Span table, int count, text name) {
    int first=0;
    int last=count;
    while(first<last) {
        int middle=(first+last)/2;
        int index=4+ZONE_INDEX_WIDTH*middle;
        int order=compare_zone(table,index,name)?;
        if(order==0) { return result::ok(index); }
        if(order<0) { last=middle; }
        else { first=middle+1; }
    }
    return result::err_with<int>(-2, "unknown IANA time-zone name");
}

/// Convert UTC milliseconds using an IANA time-zone name.
export result::Result<ZonedDateTime> at(text zone, int unix_millis) {
    if(unix_millis<ZONE_START || unix_millis>=ZONE_END) {
        return result::err_with<ZonedDateTime>(-1, "time-zone table covers years 1900 through 2100");
    }
    if(len(zone)<1 || len(zone)>=ZONE_NAME_WIDTH) {
        return result::err_with<ZonedDateTime>(-2, "unknown IANA time-zone name");
    }
    for(auto point in zone) {
        if(point==0) { return result::err_with<ZonedDateTime>(-2, "unknown IANA time-zone name"); }
    }
    auto table=ZoneTable;
    int count=read_number(table,0,4)?;
    int index=find_zone(table,count,zone)?;
    int first=read_number(table,index+ZONE_NAME_WIDTH,4)?;
    int length=read_number(table,index+ZONE_NAME_WIDTH+4,4)?;
    int last=first+length;
    int base=4+ZONE_INDEX_WIDTH*count;
    int instant=unix_millis/1000;
    while(last-first>1) {
        int middle=(first+last)/2;
        int transition=read_number(table,base+middle*ZONE_ENTRY_WIDTH,8,true)?;
        if(instant<transition) { last=middle; }
        else { first=middle; }
    }
    int offset=base+first*ZONE_ENTRY_WIDTH+8;
    int seconds=read_number(table,offset,4,true)?;
    auto value=ZonedDateTime();
    value.offset_seconds=seconds;
    value.daylight=table.get(offset+4)?!=0;
    value.unix_millis=unix_millis;
    if(value.local.from_millis(unix_millis+seconds*1000)!=0) {
        return result::err_with<ZonedDateTime>(-1, "local date is outside the supported calendar");
    }
    return result::ok(value);
}
