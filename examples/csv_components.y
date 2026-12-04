#include <csv.y>
#include <union_find.y>
#include <string_map.y>
#include <arguments.y>
#include <stdio.y>
#include <process.y>

StringIntMap names;names.init();
DisjointSet groups;
if(groups.init(STRING_MAP_CAPACITY)!=0){exit_process(1);}

int record_name(int points[1025],int length){
    if(length<1 || length>STRING_MAP_KEY_LENGTH){return -1;}
    int value[1];
    if(names.get(points,length,value)==1){return value[0];}
    int added;added=names.size();
    if(names.put(points,length,added)!=1){return -1;}
    return added;
}

ArgumentReader args;args.init();
int path[1024];int path_length;
if(args.next()!=ARG_POSITIONAL){exit_process(2);}
path_length=args.name(path,1024);
if(path_length<1 || args.next()!=ARG_END){exit_process(2);}
CsvReader input;input.init();
if(input.open_with_bom(path,path_length)!=0){exit_process(3);}

int field[1025];int length[1];int state;int first;int second;
int edges;edges=0;
state=input.next(field,1025,length);
while(state==CSV_FIELD){
    if(input.row_ended()!=0){input.close();exit_process(4);}
    first=record_name(field,length[0]);
    state=input.next(field,1025,length);
    if(first<0 || state!=CSV_FIELD || input.row_ended()==0){input.close();exit_process(4);}
    second=record_name(field,length[0]);
    if(second<0 || groups.merge(first,second)<0){input.close();exit_process(4);}
    edges++;
    state=input.next(field,1025,length);
}
if(input.close()!=0 || state!=CSV_EOF){exit_process(4);}
int count;count=groups.component_count()-(STRING_MAP_CAPACITY-names.size());
outnum(names.size());out(32);outnum(count);out(32);outnum(edges);out(10);
