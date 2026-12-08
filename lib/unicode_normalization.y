#include <number_buffer.y>

#embed NormalizationTable "unicode_normalization.dat"

#define NORM_POINT_BASE 0x110000
#define NORM_HANGUL_BASE 0xac00
#define NORM_HANGUL_COUNT 11172
#define NORM_LEAD_BASE 0x1100
#define NORM_VOWEL_BASE 0x1161
#define NORM_TAIL_BASE 0x11a7
#define NORM_VOWEL_TAIL_COUNT 588

class NormalizationData {
    private bytes::Span table;
    private int decomposition_start;
    private int decomposition_count;
    private int compatibility_start;
    private int compatibility_count;
    private int class_start;
    private int class_count;
    private int composition_start;
    private int composition_count;

    result::Status load(bool compatibility) {
        table=NormalizationTable;
        decomposition_start=table.read_u32_le(0)?;
        decomposition_count=table.read_u32_le(4)?;
        if(compatibility) {
            compatibility_start=table.read_u32_le(8)?;
            compatibility_count=table.read_u32_le(12)?;
        }
        class_start=table.read_u32_le(16)?;
        class_count=table.read_u32_le(20)?;
        composition_start=table.read_u32_le(24)?;
        composition_count=table.read_u32_le(28)?;
        return result::success();
    }

    private result::Result<int> find_decomposition(int first_row,int count,int point) const {
        int low=0;
        int high=count;
        while(low<high) {
            int middle=(low+high)/2;
            int row=first_row+middle*12;
            int candidate=table.read_u32_le(row)?;
            if(candidate==point) { return result::ok<int>(row); }
            if(candidate<point) { low=middle+1; }
            else { high=middle; }
        }
        return result::ok<int>(-1);
    }

    result::Result<int> expansion(int point) const {
        if(compatibility_count>0) {
            int row=this.find_decomposition(compatibility_start,compatibility_count,point)?;
            if(row>=0) { return result::ok<int>(row); }
        }
        return this.find_decomposition(decomposition_start,decomposition_count,point);
    }

    result::Result<int> number_at(int offset) const { return table.read_u32_le(offset); }

    result::Result<int> combining_class(int point) const {
        if(point<0x300) { return result::ok<int>(0); }
        int value=find_mapping(table,class_start,class_count,point)?;
        return result::ok<int>((value<0)?0:value);
    }

    result::Result<int> compose(int left,int right) const {
        int lead=left-NORM_LEAD_BASE;
        int vowel=right-NORM_VOWEL_BASE;
        if(lead>=0 && lead<19 && vowel>=0 && vowel<21) {
            return result::ok<int>(NORM_HANGUL_BASE+(lead*21+vowel)*28);
        }
        int syllable=left-NORM_HANGUL_BASE;
        int tail=right-NORM_TAIL_BASE;
        if(syllable>=0 && syllable<NORM_HANGUL_COUNT && syllable%28==0 && tail>0 && tail<28) {
            return result::ok<int>(left+tail);
        }
        int low=0;
        int high=composition_count;
        while(low<high) {
            int middle=(low+high)/2;
            int row=composition_start+middle*12;
            int first=table.read_u32_le(row)?;
            int second=table.read_u32_le(row+4)?;
            if(first==left && second==right) { return table.read_u32_le(row+8); }
            if(first<left || (first==left && second<right)) { low=middle+1; }
            else { high=middle; }
        }
        return result::ok<int>(-1);
    }
};

class Normalizer {
    private NormalizationData data;
    private IntBuffer cells;
    private IntBuffer sorted_marks;
    private bool scratch_open;
    private int first_mark;
    private int last_class;
    private bool needs_ordering;

    result::Status open(bool compatibility) {
        data.load(compatibility)?;
        if(cells.open()!=0) { return result::failure_with(-1,"could not allocate Unicode normalization data"); }
        return result::success();
    }

    private result::Result<int> item(int index) const {
        int cell;
        if(cells.get(index,&cell)!=1) {
            return result::err_with<int>(-1,"could not read Unicode normalization data");
        }
        return result::ok<int>(cell);
    }

    private result::Status store(int index,int cell) {
        if(cells.set(index,cell)!=1) {
            return result::failure_with(-1,"could not update Unicode normalization data");
        }
        return result::success();
    }

    private result::Status sort_short_marks(int end) {
        for(int at=first_mark+1;at<end;at++) {
            int cell=this.item(at)?;
            int rank=cell/NORM_POINT_BASE;
            int slot=at;
            while(slot>first_mark) {
                int previous=this.item(slot-1)?;
                if(previous/NORM_POINT_BASE<=rank) { break; }
                this.store(slot,previous)?;
                slot--;
            }
            this.store(slot,cell)?;
        }
        return result::success();
    }

    private result::Status sort_long_marks(int end) {
        int count=end-first_mark;
        if(!scratch_open) {
            if(sorted_marks.open()!=0) { return result::failure_with(-1,"could not allocate Unicode combining marks"); }
            scratch_open=true;
        }
        if(sorted_marks.resize(count)!=0) {
            return result::failure_with(-1,"could not allocate Unicode combining marks");
        }
        int slots[256];
        for(int at=first_mark;at<end;at++) {
            int rank=this.item(at)?/NORM_POINT_BASE;
            slots[rank]++;
        }
        int ahead=0;
        for(int rank=1;rank<256;rank++) {
            int length=slots[rank];
            slots[rank]=ahead;
            ahead+=length;
        }
        // Place equal classes in input order, as required by canonical ordering.
        for(int at=first_mark;at<end;at++) {
            int cell=this.item(at)?;
            int rank=cell/NORM_POINT_BASE;
            if(sorted_marks.set(slots[rank],cell)!=1) {
                return result::failure_with(-1,"could not order Unicode combining marks");
            }
            slots[rank]++;
        }
        int block[128];
        int offset=0;
        while(offset<count) {
            int length=count-offset;
            if(length>len(block)) { length=len(block); }
            if(sorted_marks.read(offset,block,length)!=length ||
               cells.write(first_mark+offset,block,length)!=length) {
                return result::failure_with(-1,"could not copy ordered Unicode combining marks");
            }
            offset+=length;
        }
        return result::success();
    }

    private result::Status order_marks() {
        if(!needs_ordering) { return result::success(); }
        int end=cells.length();
        if(end-first_mark<32) { this.sort_short_marks(end)?; }
        else { this.sort_long_marks(end)?; }
        needs_ordering=false;
        return result::success();
    }

    private result::Status add_scalar(int point) {
        int rank=data.combining_class(point)?;
        if(rank==0) { this.order_marks()?; }
        else if(rank<last_class) { needs_ordering=true; }
        if(cells.append(point+rank*NORM_POINT_BASE)!=1) {
            return result::failure_with(-1,"could not grow Unicode normalization data");
        }
        if(rank==0) { first_mark=cells.length(); }
        last_class=rank;
        return result::success();
    }

    result::Status add(int point) {
        if(point<128) { return this.add_scalar(point); }
        int syllable=point-NORM_HANGUL_BASE;
        if(syllable>=0 && syllable<NORM_HANGUL_COUNT) {
            this.add_scalar(NORM_LEAD_BASE+syllable/NORM_VOWEL_TAIL_COUNT)?;
            this.add_scalar(NORM_VOWEL_BASE+(syllable%NORM_VOWEL_TAIL_COUNT)/28)?;
            int tail=syllable%28;
            if(tail>0) { this.add_scalar(NORM_TAIL_BASE+tail)?; }
            return result::success();
        }
        int row=data.expansion(point)?;
        if(row<0) { return this.add_scalar(point); }
        int offset=data.number_at(row+4)?;
        int count=data.number_at(row+8)?;
        for(int index=0;index<count;index++) { this.add_scalar(data.number_at(offset+index*4)?)?; }
        return result::success();
    }

    private result::Result<int> recompose(int count) {
        int written=0;
        int starter_position=-1;
        int starter=0;
        int preceding_class=0;
        for(int index=0;index<count;index++) {
            int cell=this.item(index)?;
            int point=cell%NORM_POINT_BASE;
            int rank=cell/NORM_POINT_BASE;
            if(starter_position>=0 && (preceding_class==0 || preceding_class<rank)) {
                int composite=data.compose(starter,point)?;
                if(composite>=0) {
                    starter=composite;
                    this.store(starter_position,starter)?;
                    continue;
                }
            }
            if(rank==0) {
                starter_position=written;
                starter=point;
            }
            this.store(written,point)?;
            written++;
            preceding_class=rank;
        }
        return result::ok<int>(written);
    }

    result::Result<strings::OwnedText> finish(bool composed) {
        this.order_marks()?;
        int count=cells.length();
        if(composed) { count=this.recompose(count)?; }
        ByteBuffer output;
        output.init();
        if(output.open(count)!=0) {
            return result::err_with<strings::OwnedText>(-1,"could not allocate normalized text");
        }
        defer output.close();
        int points[128];
        int encoded[512];
        int offset=0;
        while(offset<count) {
            int length=count-offset;
            if(length>len(points)) { length=len(points); }
            if(cells.read(offset,points,length)!=length) {
                return result::err_with<strings::OwnedText>(-1,"could not read normalized text");
            }
            for(int index=0;index<length;index++) { points[index]%=NORM_POINT_BASE; }
            int size=utf8_encode(points,length,encoded,len(encoded));
            if(size<0 || output.append(encoded,size)!=size) {
                return result::err_with<strings::OwnedText>(-1,"could not encode normalized text");
            }
            offset+=length;
        }
        return strings::from_utf8(bytes::Span(output.handle,0,output.size()));
    }

    void close() {
        cells.close();
        sorted_marks.close();
    }
};

/// Normalize Unicode text in NFC, NFD, NFKC, or NFKD using Unicode 15.0.
export result::Result<strings::OwnedText> normalize(text source,text form="NFC") {
    bool compatibility=form=="NFKC" || form=="NFKD";
    bool composed=form=="NFC" || form=="NFKC";
    if(!compatibility && !composed && form!="NFD") {
        return result::err_with<strings::OwnedText>(-1,"normalization form must be NFC, NFD, NFKC, or NFKD");
    }
    if(strings::byte_size(source)==len(source)) { return strings::concat(source,""); }
    using auto normalization=Normalizer();
    normalization.open(compatibility)?;
    for(auto point in source) { normalization.add(point)?; }
    return normalization.finish(composed);
}
