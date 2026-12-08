#ifndef __PATH_RULES_Y__
#define __PATH_RULES_Y__

namespace path_rules {
    int separator(int point, int windows) {
        return (point==47 || (windows==1 && point==92))?1:0;
    }

    int drive(int first, int second) {
        return (second==58 && ((first>=65 && first<=90) || (first>=97 && first<=122)))?1:0;
    }

    int needs_separator(int first, int last, int length, int windows) {
        if(length==0 || separator(last,windows)==1) { return 0; }
        // C:leaf remains relative to the current directory on drive C.
        if(windows==1 && length==2 && drive(first,last)==1) { return 0; }
        return 1;
    }

    int valid_point(int point, int windows) {
        if(point<=0 || point>1114111 || (point>=55296 && point<=57343) || point==47) { return 0; }
        if(windows==1 && (point==92 || point==58)) { return 0; }
        return 1;
    }
}

#endif
