#include <utc_time.y>
#include <checked_math.y>
import std.bytes as bytes;
import std.result as result;
import std.text as strings;

export int now_millis() {
    return unix_millis();
}

export result::Result<int> parse_utc(text timestamp) {
    int length=len(timestamp);
    if(length<20 || length>24) {
        return result::err_with<int>(-1, "expected a UTC timestamp ending in Z");
    }
    int input[24];
    for(auto index,auto point in timestamp) { input[index]=point; }
    UtcDateTime date;
    int millis[1];
    if(date.parse(input, length)!=0 || date.to_millis(millis)!=0) {
        return result::err_with<int>(-1, "invalid UTC timestamp");
    }
    return result::ok(millis[0]);
}

/// Parse a calendar timestamp with Z or a numeric +HH:MM or -HH:MM offset.
export result::Result<int> parse_iso(text timestamp) {
    int length=len(timestamp);
    if(length<20 || length>29) {
        return result::err_with<int>(-1, "expected a timestamp with an explicit offset");
    }
    int input[29];
    for(auto index,auto point in timestamp) { input[index]=point; }
    if(input[10]=='t') { input[10]='T'; }

    int offset=0;
    int last=input[length-1];
    if(last=='Z' || last=='z') {
        input[length-1]='Z';
    } else {
        if(length<25) {
            return result::err_with<int>(-1, "expected a timestamp with an explicit offset");
        }
        int start=length-6;
        int sign=input[start];
        int hours=utc_read_digits(input,start+1,2);
        int minutes=utc_read_digits(input,start+4,2);
        if((sign!='+' && sign!='-') || input[start+3]!=':' || hours<0 || hours>23 || minutes<0 || minutes>59) {
            return result::err_with<int>(-1, "invalid timestamp offset");
        }
        offset=hours*60+minutes;
        if(sign=='-') { offset=-offset; }
        input[start]='Z';
        length=start+1;
    }

    UtcDateTime date;
    int millis[1];
    if(date.parse(input,length)!=0 || date.to_millis(millis)!=0) {
        return result::err_with<int>(-1, "invalid calendar timestamp");
    }
    return result::ok(millis[0]-offset*60000);
}

/// Format a millisecond instant in the requested fixed offset.
export result::Result<strings::OwnedText> format_iso(int millis,int offset_minutes=0) {
    if(offset_minutes < -1439 || offset_minutes > 1439) {
        return result::err_with<strings::OwnedText>(-1, "timestamp offset must be from -1439 to 1439 minutes");
    }
    int local;
    UtcDateTime date;
    if(!checked::add(millis,offset_minutes*60000,&local) || date.from_millis(local)!=0) {
        return result::err_with<strings::OwnedText>(-2, "time is outside the supported calendar");
    }

    int output[30];
    int length=date.format(output,len(output));
    if(offset_minutes!=0) {
        output[length-1]=(offset_minutes<0)?'-':'+';
        int offset=(offset_minutes<0)?-offset_minutes:offset_minutes;
        utc_write_digits(output,length,2,offset/60);
        output[length+2]=':';
        utc_write_digits(output,length+3,2,offset%60);
        length+=5;
    }
    using auto buffer=bytes::with_capacity(length)?;
    buffer.append(output[:length])?;
    return strings::from_utf8(buffer.view());
}

export result::Result<strings::OwnedText> format_utc(int millis) {
    if(millis<UTC_MIN_MILLIS || millis>UTC_MAX_MILLIS) {
        return result::err_with<strings::OwnedText>(-2, "UTC time is outside the supported calendar");
    }
    return format_iso(millis);
}
