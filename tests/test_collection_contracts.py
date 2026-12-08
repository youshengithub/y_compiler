"""Check collection mutations, iteration snapshots, and comprehensions."""

from json import dumps
import unittest
from unittest.mock import patch

from src.frontend.preprocessor import SourceError
from src.vm import system
from tests.harness import seeded_random
from tests.test_usability import execute


READONLY_DICTIONARIES_PROGRAM = r'''
import std.collections as collections;

result::Status read_numeric(const ref collections::Dict<int> source) {
    println(source.get("梨").value_or(-1));
    println(source.require("梨")?);
    println(source.get("不存在").is_some());
    println(source.require("不存在").is_ok());
    return result::success();
}

result::Result<text::OwnedText> read_text(const ref collections::TextDict source) {
    using auto empty=source.get("")?;
    using auto absent=source.get("不存在")?;
    println(empty.is_some());
    println(len(empty.value_or("默认")));
    println(absent.is_some());
    println(source.contains("梨"));
    return source.require("梨");
}

result::Result<collections::List<real>> read_numbers(const ref collections::ListDict<real> source) {
    println(source.contains("甲"));
    return source.require("甲");
}

result::Result<collections::TextList> read_words(const ref collections::TextGroups source) {
    println(source.contains("甲"));
    return source.require("甲");
}

result::Status main() {
    collections::Dict<int> amounts;
    defer amounts.close();
    amounts.set("梨",0)?;
    read_numeric(&amounts)?;

    collections::TextDict descriptions;
    defer descriptions.close();
    descriptions.set("梨","甜\0🍐")?;
    descriptions.set("","")?;
    using auto saved_text=read_text(&descriptions)?;
    descriptions.clear();
    println(saved_text.view());

    collections::ListDict<real> numbers;
    defer numbers.close();
    numbers.append("甲",1.25)?;
    numbers.append("甲",2.5)?;
    using auto saved_numbers=read_numbers(&numbers)?;
    numbers.clear();
    println(saved_numbers.sum());

    collections::TextGroups words;
    defer words.close();
    words.append("甲","梨")?;
    words.append("甲","桃")?;
    using auto saved_words=read_words(&words)?;
    words.clear();
    using auto joined=saved_words.join("/")?;
    println(joined.view());
    return result::success();
}
'''
READONLY_DICTIONARIES_OUTPUT = "0\n0\nfalse\nfalse\ntrue\n0\nfalse\ntrue\n甜\0🍐\ntrue\n3.75\ntrue\n梨/桃\n"

EMPTY_SLICE_PROGRAM = '''
int count(const text values[]) { return len(values); }
int count(const int values[],int offset) { return len(values)+offset; }
int forward(int values[]) {
    auto view=values[-4:9];
    return len(view);
}
int inferred<T:plain>(const T values[],T example) { return len(values); }
int explicit<T:plain>(const T values[]) { return len(values); }
int variadic(int... values) { return len(values); }
class Entry {
    int size;
    void init(const real values[]) { size=len(values); }
    int words(const text values[]) const { return len(values); }
};
int calls;
text key() { calls++; return "空"; }

result::Status main() {
    println(count([]));
    println(count(offset=2,values=[]));
    println(forward([]));
    println(inferred([],1.25));
    println(explicit<int>([]));
    println(variadic());
    auto callback=&forward;
    println(callback([]));
    auto entry=Entry([]);
    println(entry.size);
    println(entry.words(values=[]));
    println(any([]));
    println(all([]));
    println(sum([]));
    println(sum<real>([]));
    println(min([]).is_some());
    println(max<real>([]).value_or(2.5));
    auto list_empty=list(values=[])?;
    list_empty.append(7)?;
    println(list_empty.sum());
    auto sorted_empty=sorted(reverse=true,values=[])?;
    sorted_empty.append(8)?;
    println(sorted_empty.sum());
    auto sorted_real=sorted<real>([])?;
    sorted_real.append(0.25)?;
    println(sorted_real.sum());
    auto literals={};
    auto factories=dict(entries=[])?;
    literals["甲"]=4;
    factories["乙"]=5;
    println(literals["甲"]+factories["乙"]);

    auto groups={key():[], "实数":[2.25], "覆盖":[1.0], "覆盖":[]};
    println(calls);
    println(groups.contains("空"));
    auto empty=groups["空"];
    auto real_values=groups["实数"];
    auto replaced=groups["覆盖"];
    println(len(empty));
    println(real_values.sum());
    println(len(replaced));
    groups["实数"]=[];
    auto reset=groups["实数"];
    println(len(reset));
    println(real_values.sum());

    auto defaults={"甲":[], "乙":[]};
    defaults.append("甲",9)?;
    auto numbers=defaults["甲"];
    println(numbers.sum());
    return result::success();
}
'''
EMPTY_SLICE_OUTPUT = ("0\n2\n0\n0\n0\n0\n0\n0\n0\nfalse\ntrue\n0\n0\nfalse\n2.5\n7\n8\n0.25\n9\n"
                      "1\ntrue\n0\n2.25\n0\n0\n2.25\n9\n")

UNPACKED_COMPREHENSION_PROGRAM = '''
int created;
int tested;
int projected;
real[3][2] collect(real value) {
    created++;
    return [[4.0,value],[2.0,5.0],[6.0,0.25]];
}
bool keep(real flag) { tested++; return flag>2.0; }
real project(real value) { projected++; return value+0.5; }

result::Status main() {
    real value=7.0;
    auto selected=[project(value) for [flag,value] in collect(value) if keep(flag)];
    println(selected.sum());
    println(created);
    println(tested);
    println(projected);
    println(value);

    auto entries={"梨🍐":2,"柚子":3};
    auto words=[name for [name, count] in entries.items()? if count>2];
    auto sizes=[size for [_,size] in [[3,4],[6,5]]];
    auto ignored=[1 for [_,_] in [[3,4],[6,5]]];
    using auto joined=words.join("|")?;
    println(joined.view());
    println(sizes.sum());
    println(ignored.sum());
    return result::success();
}
'''
UNPACKED_COMPREHENSION_OUTPUT = "8.25\n1\n3\n2\n7\n柚子\n9\n2\n"


def list_edit_helpers_program():
    random = seeded_random(64455)
    integer_cases = [
        ([1,2,1,3], 1, (1, 4)), ([0], 0, (-(1 << 63), (1 << 63)-1)), ([3,2], 4, (-3,-1)),
        ([1,2,1], 1, (2,1)), ([3,3], 3, (4,2)),
    ]
    text_cases = [
        (["", "甲", "", "梨\0🍐"], "", (1, 4)), (["e\u0301", "é", "É", "é"], "é", (-3,-1)),
        (["甲\0乙", "甲", "🍐"], "甲\0乙", (-1,8)), (["梨", "梨🍐"], "missing", (0,2)),
    ]
    for cases, alphabet in (
        (integer_cases, (-1, 0, 1, 2, 3, 17)),
        (text_cases, ("", "\0", "x\0", "🍐", "甲", "e\u0301", "é")),
    ):
        for _ in range(14):
            cases.append((random.choices(alphabet, k=random.randrange(1, 10)), random.choice(alphabet),
                          (random.randrange(-12, 13), random.randrange(-12, 13))))
    body, expected, helpers = [], [], []
    for name, kind, cases in (("numbers", "int", integer_cases), ("words", "text", text_cases)):
        helpers.append(f'''
        result::Status check_{name}(const {kind} input[],{kind} target,int start,int stop) {{
            using auto items=list(input)?;
            println(items.count(target));
            println(items.index(target,start=start,stop=stop).value_or(-1));
            println(items.index(target).value_or(-1));
            using auto before=items.reversed()?;
            println(items.remove(target)?);
            items.reverse()?;
            println(len(items));
            for(auto item in items) {{ println(item); }}
            items.clear();
            println(items.remove(target)?);
            println(items.index(target).is_some());
            items.reverse()?;
            println(len(before));
            for(auto item in before) {{ println(item); }}
            return result::success();
        }}
        ''')
        for values, target, (start, stop) in cases:
            body.append(f"check_{name}({dumps(values, ensure_ascii=False)},{dumps(target, ensure_ascii=False)},"
                        f"{start},{stop})?;")
            index = values.index(target, start, stop) if target in values[start:stop] else -1
            found = target in values
            mutated = list(values)
            if found:
                mutated.remove(target)
            expected.extend(map(str, (values.count(target), index, values.index(target) if found else -1,
                                      str(found).lower(), len(mutated), *reversed(mutated), "false", "false",
                                      len(values), *reversed(values))))
    body.extend((
        "let special=real_from_bits(0x7ff8000000000007);",
        "using auto real_values=list([special,-0.0,0.0,5.25])?;",
        "println(real_values.count(0.0));",
        "println(real_values.index(special).is_some());",
        "real_values.reverse()?;",
        "bool signed_zero=real_bits(real_values[2])==0x8000000000000000;",
        "bool retained_nan=real_bits(real_values[3])==0x7ff8000000000007;",
        "println(signed_zero); println(retained_nan);",
    ))
    expected.extend(("2", "false", "true", "true"))
    source = "\n".join(helpers) + "\nresult::Status main() {\n" + "\n".join(body) + "\nreturn result::success();\n}\n"
    return source, "\n".join(expected) + "\n"


def stable_sort_program():
    random = seeded_random(51127)
    rows = [[31, 12, 29, 13, 28, 11, 30], [12, 11, 10], [99], [12, 21, 22, 13], list(range(98, 10, -2))]
    rows.extend(random.choices(range(70), k=length) for length in (2, 3, 5, 9, 16, 17, 33, 64, 65))
    source = r'''
    bool by_key(int left,int right,bool reverse) {
        int left_key=left/10;
        int right_key=right/10;
        if(reverse) { return left_key>right_key; }
        return left_key<right_key;
    }
    result::Status check(const int input[],bool reversed_order) {
        using auto items=list(input)?;
        using auto copy=items.sorted_by(&by_key,reversed_order)?;
        for(auto value in items) { println(value); }
        for(auto value in copy) { println(value); }
        items.sort_by(&by_key,reverse=reversed_order)?;
        for(auto value in items) { println(value); }
        return result::success();
    }
    result::Status main() {
        CASES
        let a=real_from_bits(0x7ff8000000000041);
        let b=real_from_bits(0x7ff8000000000042);
        using auto reals=list([a,0.0,-0.0,b,-2.0])?;
        for(int mode=0;mode<2;mode++) {
            using auto ordered=reals.sorted(reverse=(mode==1))?;
            for(auto value in ordered) { println(real_bits(value)); }
        }
        return result::success();
    }
    '''
    calls, expected = [], []
    for row in rows:
        for reverse in (False, True):
            calls.append(f"check({dumps(row)},{str(reverse).lower()})?;")
            ordered = sorted(row, key=lambda value: value // 10, reverse=reverse)
            expected.extend(str(value) for value in (*row, *ordered, *ordered))
    minus_two = -4611686018427387904
    minus_zero = -(1 << 63)
    expected.extend(map(str, (
        minus_two, 0, minus_zero, 0x7FF8000000000041, 0x7FF8000000000042,
        0, minus_zero, minus_two, 0x7FF8000000000041, 0x7FF8000000000042,
    )))
    return source.replace("CASES", "\n".join(calls)), "\n".join(expected) + "\n"


def text_sort_program():
    random = seeded_random(35912)
    alphabet = ("", "\0", "A", "a", "a\0b", "a\0c", "é", "e\u0301", "水果", "𐍈", "🧪", "🍐", "\uffff")
    rows = [list(alphabet), [""], ["same"] * 9, ["梨", "梨甲", "梨乙", "梨🍐"][::-1]]
    rows += [random.choices(alphabet, k=random.randrange(1, 24)) for _ in range(20)]
    helpers = '''
    result::Status show(const text input[]) {
        using auto original=list(input)?;
        using auto ascending=sorted(original)?;
        using auto descending=sorted(input,reverse=true)?;
        using auto before=original.join("|")?;
        println(before.view());
        original.sort()?;
        using auto after=original.join("|")?;
        println(after.view());
        original.sort(reverse=true)?;
        using auto reversed=original.join("|")?;
        println(reversed.view());
        using auto copy=ascending.join("|")?;
        using auto factory=descending.join("|")?;
        println(copy.view());println(factory.view());
        return result::success();
    }
    result::Result<collections::TextList> independent() {
        using auto original=list(["猫","梨","苹果"])?;
        return original.sorted(reverse=true);
    }
    bool by_magnitude(int left,int right,bool reverse) {
        int a=(left<0) ? -left : left;
        int b=(right<0) ? -right : right;
        if(a==b) {
            if(reverse) { return left>right; }
            return left<right;
        }
        if(reverse) { return a>b; }
        return a<b;
    }
    '''
    statements = [f"show({dumps(row, ensure_ascii=False)})?;" for row in rows]
    statements.extend((
        "using auto empty=list<text>();", "empty.sort()?;", "println(empty.size());",
        "using auto copy=independent()?;", 'using auto name=copy.join("|")?;', "println(name.view());",
        "using auto numbers=list([4,-3,0,5,-5,3,1])?;", "numbers.sort_by(&by_magnitude)?;",
        "for(auto value in numbers) { println(value); }",
        "numbers.sort_by(&by_magnitude,reverse=true)?;", "for(auto value in numbers) { println(value); }",
        "return result::success();",
    ))
    expected = []
    for row in rows:
        ascending = sorted(row)
        expected.extend("|".join(items) for items in (row, ascending, ascending[::-1], ascending, ascending[::-1]))
    expected.extend(("0", "苹果|猫|梨", "0", "1", "-3", "3", "4", "-5", "5",
                     "5", "-5", "4", "3", "-3", "1", "0"))
    code = helpers + "\nresult::Status main() {\n" + "\n".join(statements) + "\n}\n"
    return code, "\n".join(expected) + "\n"


def array_range_program():
    random = seeded_random(290410)
    minimum, maximum = -(1 << 63), (1 << 63) - 1
    values = [11, 22, 33, 44, 55, 66]
    bounds = (minimum, -8, -6, -3, -1, 0, 1, 3, 5, 6, 12, maximum)
    pairs = [(first, last) for first in bounds for last in bounds[::3]]
    pairs.extend((random.choice(bounds), random.choice(bounds)) for _ in range(18))
    entries = [f"check({first},{last});" for first, last in pairs]
    expected = []
    for first, last in pairs:
        items = values[first:last]
        expected.extend((str(len(items)), *map(str, items), str(len(items[1:-1]))))
        if items:
            expected.append(str(items[-1]))
    source = '''
    int written;
    int bound(int order,int number) { written=written*10+order; return number; }
    void check(int first,int last) {
        auto values=[11,22,33,44,55,66];
        auto section=values[first:last];
        println(len(section));
        for(auto item in section) { println(item); }
        println(len(values[first:last][1:-1]));
        if (len(section)>0) { println(values[first:last][len(section)-1]); }
    }
    int original_sum(const int numbers[]) { return sum(numbers[1:-1]); }
    class Row {
        int code;
        void init(int value) { code=value; }
    };
    int main() {
    ''' + "\n".join(entries) + '''
        auto sample=[10,20,30,40,50];
        println(original_sum(sample));
        auto view=sample[bound(1,1):bound(2,-1)];
        println(written);
        view[0]=91;
        println(sample[1]);
        auto inner=view[1:];
        inner[0]=73;
        println(sample[2]);
        println(sum(sample[:2]));
        println(sum(sample[:]));
        println(len(sample[4:1]));
        auto rows=[Row(2),Row(7),Row(11)];
        auto first_two=rows[:2];
        first_two[1].code=99;
        println(rows[1].code);
        return 0;
    }
    '''
    expected.extend(("90", "12", "91", "73", "101", "264", "0", "99"))
    return source, "\n".join(expected) + "\n"


def set_model_program():
    random = seeded_random(197439)
    data = [-(1 << 63), (1 << 63)-1, -1, 0, *[index * 256 for index in range(-47, 48)]]
    operations = [(0, value) for value in data]
    operations += [(1, value) for value in data[::2]]
    operations += [(random.randrange(3), random.choice(data)) for _ in range(420)]
    model = set()
    expected = []
    for operation, value in operations:
        if operation == 0:
            expected.append(str(value not in model).lower())
            model.add(value)
        elif operation == 1:
            expected.append(str(value in model).lower())
            model.discard(value)
        else:
            expected.append(str(int(value in model)))
    expected.extend((str(len(model)), *map(str, sorted(model))))

    entries = ["甲", "", "梨🍐", "A", "a", "é", "e\u0301", "\0", "a\0b"]
    text_items = [dumps(item, ensure_ascii=False) for item in entries]
    model = set()
    text_ops = []
    for _ in range(90):
        operation, index = random.randrange(3), random.randrange(len(entries))
        value = entries[index]
        text_ops.append((operation, index))
        if operation == 0:
            expected.append(str(value not in model).lower())
            model.add(value)
        elif operation == 1:
            expected.append(str(value in model).lower())
            model.discard(value)
        else:
            expected.append(str(int(value in model)))
    expected.extend((str(len(model)), str(sum(map(len, model))), "0", "3", "1", "6", "2"))

    def rows(pairs):
        return "[" + ",".join(f"[{first},{second}]" for first, second in pairs) + "]"

    source = r"""
    result::Status main() {
        using auto numbers=sets::IntSet();
        auto actions=""" + rows(operations) + r""";
        for(auto [operation,value] in actions) {
            if(operation==0) { println(numbers.add(value)?); }
            else if(operation==1) { println(numbers.remove(value)); }
            else { println(value in numbers); }
        }
        println(len(numbers));
        using auto before=numbers.values()?;
        numbers.clear();
        before.sort()?;
        for(auto value in before) { println(value); }

        using auto words=sets::TextSet();
        text names[""" + str(len(entries)) + "]=" + "[" + ",".join(text_items) + "]" + r""";
        auto text_actions=""" + rows(text_ops) + r""";
        for(auto [operation,index] in text_actions) {
            if(operation==0) { println(words.add(names[index])?); }
            else if(operation==1) { println(words.remove(names[index])); }
            else { println(names[index] in words); }
        }
        println(len(words));
        int total=0;
        for(auto value in words) {
            total+=len(value);
            words.clear();
        }
        println(total);
        println(len(words));

        using auto initial=set(["梨","梨","桃🍐",""])?;
        println(len(initial));
        println("桃🍐" in initial);
        using auto one=set([1,1,2,3])?;
        int sum=0;
        for(auto value in one) { sum+=value; one.clear(); }
        println(sum);
        auto doubled=[value*2 for value in set([1,2,3,1])? if value>=2];
        println(len(doubled));
        return result::success();
    }
    """
    return source, "\n".join(expected) + "\n"


class CollectionContractTests(unittest.TestCase):
    def test_comprehension_unpacks_fixed_rows_and_text_record_lists(self):
        self.assertEqual(execute(UNPACKED_COMPREHENSION_PROGRAM), UNPACKED_COMPREHENSION_OUTPUT)

    def test_comprehension_unpacking_requires_distinct_bindings_and_a_fixed_shape(self):
        cases = (
            ("[a for [a,b] in [[1,2,3]]]", "destructuring needs 3 variables, got 2"),
            ("[a for [a,a] in [[1,2]]]", "destructuring requires distinct variable names"),
            ("[a for [a,b] in [1,2]]", "destructuring requires an array or a value with fields"),
            ("[1 for [_,_] in [[1,2,3]]]", "destructuring needs 3 variables, got 2"),
            ("[a for [a,b] in dictionary]", "use items\\(\\)\\? to destructure dictionary entries"),
        )
        for expression, message in cases:
            code = 'result::Status main(){auto dictionary={"key":1};auto values=' + expression + ';return result::success();}'
            with self.subTest(expression=expression), self.assertRaisesRegex(SourceError, message):
                execute(code)

    def test_empty_slice_uses_its_parameter_context_and_can_populate_dictionary_rows(self):
        self.assertEqual(execute(EMPTY_SLICE_PROGRAM), EMPTY_SLICE_OUTPUT)
        self.assertEqual(execute('int main(){auto counts={};println(len(counts));return 0;}'), "0\n")

    def test_empty_slice_does_not_invent_array_dimensions_or_resolve_ambiguous_types(self):
        cases = (
            ("auto values=[];", "cannot infer the type of an empty array"),
            ("int length(int values[2]){return 0;} int main(){return length([]);}",
             "cannot infer the type of an empty array"),
            ("int length<T:plain>(const T values[]){return len(values);} int main(){return length([]);}",
             "cannot infer type arguments T"),
            ("int length(const int values[]){return 1;} int length(const text values[]){return 2;}"
             "int main(){return length([]);}", "ambiguous overload for 'length'"),
            ('result::Status main(){auto groups={"empty":[], "first":[3], "second":[1.5]};'
             'return result::success();}', "list-valued dictionary needs one-dimensional numeric values of the same type"),
        )
        for source, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(SourceError, message):
                execute(source)

    def test_stable_sort_matches_python_for_ties_in_both_directions(self):
        source, expected = stable_sort_program()
        self.assertEqual(execute(source), expected)

    def test_sort_leaves_original_list_intact_after_a_mid_merge_write_fails(self):
        source = '''
        result::Status main() {
            using auto values=list([4,3,2,1,0])?;
            println(values.sort().is_ok());
            for(auto item in values) { println(item); }
            values.sort()?;
            for(auto item in values) { println(item); }
            return result::success();
        }
        '''
        original = system.SystemServices._buffer_call
        writes = 0

        def fail_midway(services, memory, arguments):
            nonlocal writes
            if arguments[0] == system._BUFFER_WRITE_CELLS:
                writes += 1
                if writes == 5:
                    return -1
            return original(services, memory, arguments)

        with patch.object(system.SystemServices, "_buffer_call", fail_midway):
            self.assertEqual(execute(source), "false\n4\n3\n2\n1\n0\n0\n1\n2\n3\n4\n")
        self.assertGreater(writes, 5)

    def test_list_search_removal_and_reverse_match_python(self):
        source, expected = list_edit_helpers_program()
        self.assertEqual(execute(source), expected)

    def test_list_reverse_preserves_state_on_allocation_failure(self):
        source = '''
        result::Status main() {
            using auto values=list([1,2,3])?;
            println(values.reverse().is_ok());
            for(auto item in values) { println(item); }
            values.reverse()?;
            for(auto item in values) { println(item); }
            return result::success();
        }
        '''
        original_call = system.SystemServices._buffer_call
        openings = 0

        def fail_second_open(services, memory, arguments):
            nonlocal openings
            if arguments[0] == system._BUFFER_OPEN:
                openings += 1
                if openings == 2:
                    return -1
            return original_call(services, memory, arguments)

        with patch.object(system.SystemServices, "_buffer_call", fail_second_open):
            self.assertEqual(execute(source), "false\n1\n2\n3\n3\n2\n1\n")
        self.assertEqual(openings, 3)

    def test_integer_and_text_sets_match_python_after_mutation_and_rehash(self):
        source, expected = set_model_program()
        self.assertEqual(execute(source), expected)

    def test_integer_set_growth_failure_keeps_all_members_and_can_be_retried(self):
        source = """
            result::Status main() {
                using auto values=set([1,2,3,4,5,6])?;
                println(values.add(99).is_ok());
                println(len(values));
                int total=0;
                for(auto value in values) { total+=value; }
                println(total);
                println(99 in values);
                println(values.add(99)?);
                println(len(values));
                return result::success();
            }
        """
        original = system.SystemServices._buffer_call
        failures = 0

        def fail_first_growth(services, memory, arguments):
            nonlocal failures
            if arguments[0] == system._BUFFER_RESIZE and arguments[4] == 256 and failures == 0:
                failures += 1
                return -1
            return original(services, memory, arguments)

        with patch.object(system.SystemServices, "_buffer_call", fail_first_growth):
            self.assertEqual(execute(source), "false\n6\n21\n0\ntrue\n7\n")
        self.assertEqual(failures, 1)

    def test_numeric_list_matches_python_across_interleaved_mutations(self):
        random = seeded_random(57613)
        model = []
        expected = []
        commands = [
            (1, 0, 0), (2, -1, 7), (3, -1, 1), (4, -1, 0), (6, 1, 0), (7, 0, 0),
            (8, -(1 << 63), 10), (8, (1 << 63) - 1, 20), (8, -1, 30), (9, -2, 0), (9, -(1 << 63), 0),
        ]
        for index in range(270):
            operation = 0 if index % 3 == 0 else random.randrange(10)
            a, b = random.randint(-22, 22), random.randint(-22, 22)
            commands.append((operation, a, b))
        for index, (operation, a, b) in enumerate(commands):
            if operation == 0:
                model.append(a)
            elif operation == 1:
                expected.append(str(model.pop()) if model else "none")
            elif operation == 2:
                valid = -len(model) <= a < len(model)
                expected.append(str(valid).lower())
                if valid:
                    model[a] = b
            elif operation == 3:
                window = model[a:b]
                expected.extend((str(len(window)), *map(str, window)))
            elif operation == 4:
                expected.append(str(model[a]) if -len(model) <= a < len(model) else "none")
            elif operation == 5:
                model.extend((a, b, a + b))
            elif operation == 6:
                expected.extend((str(len(model)), *map(str, sorted(model, reverse=a < 0))))
                if b < 0:
                    model.sort(reverse=a < 0)
            elif operation == 7:
                expected.append(str(a in model).lower())
                if a == 0:
                    model.clear()
            elif operation == 8:
                model.insert(a, b)
            else:
                expected.append(str(model.pop(a)) if -len(model) <= a < len(model) else "none")
            if index % 6 == 0:
                expected.extend((str(len(model)), str(sum(model)), str(min(model, default=999)),
                                 str(max(model, default=-999)), *map(str, model)))
        source = '''
        void show(result::Result<int> value) {
            if(value.is_ok()) { println(value.value()); }
            else { println("none"); }
        }
        result::Status main() {
            using auto values=list<int>();
            int commands[COUNT][3]=COMMANDS;
            for(int index=0;index<COUNT;index++) {
                int kind=commands[index][0];
                int a=commands[index][1];
                int b=commands[index][2];
                switch(kind) {
                    case 0: values.append(a)?; break;
                    case 1: show(values.pop()); break;
                    case 2: println(values.set(a,b).is_ok()); break;
                    case 3: {
                        using auto window=values.section(a,b)?;
                        println(window.size());
                        for(auto item in window) { println(item); }
                        break;
                    }
                    case 4: show(values.get(a)); break;
                    case 5: {
                        int added[3]=[a,b,a+b];
                        values.extend(added)?;
                        break;
                    }
                    case 6: {
                        using auto sorted=values.sorted(a<0)?;
                        println(sorted.size());
                        for(auto item in sorted) { println(item); }
                        if(b<0) { values.sort(a<0)?; }
                        if(sorted.size()>0) { sorted.set(0,997)?; }
                        break;
                    }
                    case 7:
                        println(values.contains(a));
                        if(a==0) { values.clear(); }
                        break;
                    case 8: values.insert(a,b)?; break;
                    case 9: show(values.pop(a)); break;
                }
                if(index%6==0) {
                    println(len(values));
                    println(values.sum());
                    println(values.min().value_or(999));
                    println(values.max().value_or(-999));
                    for(auto item in values) { println(item); }
                }
            }
            return result::success();
        }
        '''.replace("COUNT", str(len(commands))).replace("COMMANDS", repr([list(item) for item in commands]))
        actual = execute(source).splitlines()
        self.assertEqual(len(actual), len(expected))
        for index, (got, wanted) in enumerate(zip(actual, expected, strict=True)):
            with self.subTest(observation=index):
                self.assertEqual(got, wanted)

    def test_dictionary_iteration_observes_a_snapshot_while_source_is_replaced(self):
        output = execute(r'''
        result::Status main() {
            using auto mapping=dict<int>();
            mapping["梨"]=1;
            mapping["a\0b"]=2;
            mapping[""]=3;
            int seen=0;
            for(auto key,auto value in mapping) {
                if(seen==0) {
                    mapping.clear();
                    mapping["new"]=99;
                }
                println(f"{key}:{value}");
                seen++;
            }
            println(seen);
            println(len(mapping));
            println(mapping["new"]);
            println(mapping.contains("梨"));
            return result::success();
        }
        ''').splitlines()
        self.assertCountEqual(output[:3], ["梨:1", "a\0b:2", ":3"])
        self.assertEqual(output[3:], ["3", "1", "99", "false"])

    def test_text_dictionary_iteration_keeps_keys_and_values_after_source_clear(self):
        output = execute(r'''
        result::Status main() {
            auto colors={"a\0🍐":"色\0","":""};
            int seen=0;
            for(auto key,auto value in colors) {
                if(seen==0) {
                    colors.clear();
                    colors["更新"]="成";
                }
                println(key+":"+value);
                seen++;
            }
            println(seen);
            using auto saved=colors.require("更新")?;
            println(saved.view());
            return result::success();
        }
        ''').splitlines()
        self.assertCountEqual(output[:2], ["a\0🍐:色\0", ":"])
        self.assertEqual(output[2:], ["2", "成"])

    def test_dictionary_lookups_accept_readonly_receivers_and_keep_owned_copies(self):
        self.assertEqual(execute(READONLY_DICTIONARIES_PROGRAM), READONLY_DICTIONARIES_OUTPUT)

    def test_dictionary_mutations_still_require_writable_receivers(self):
        cases = (
            ("Dict<int>", 'set("梨", 1)'),
            ("TextDict", 'remove("梨")'),
            ("ListDict<real>", 'append("梨", 1.25)'),
            ("TextGroups", "clear()"),
        )
        for kind, call in cases:
            source = f"void mutate(const ref collections::{kind} source) {{ source.{call}; }}"
            with self.subTest(kind=kind), self.assertRaisesRegex(SourceError, "requires a writable receiver"):
                execute(source)

    def test_implicit_defaultdict_accepts_explicit_type_arguments(self):
        self.assertEqual(execute('''
        int main() {
            using auto grouped=defaultdict<real>();
            outnum(grouped.size());
            return 0;
        }
        '''), "0")

    def test_explicit_generic_call_keeps_local_defaultdict_and_falls_back_elsewhere(self):
        source = '''
        namespace alternate {
            T defaultdict<T>(T value=7) { return value; }
            real sample() { return defaultdict<real>()+0.25; }
        }
        result::Status main() {
            using auto grouped=defaultdict<real>();
            grouped.append("sample",1.25)?;
            grouped.append("sample",2.5)?;
            using auto values=grouped.require("sample")?;
            println(values.sum());
            println(alternate::sample());
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "3.75\n7.25\n")

    def test_record_list_section_owns_nested_text_after_source_is_replaced(self):
        source = r'''
        data class Label { text value; int count; };
        class Row {
            Label label;
            text note;
            void init(Label first, text second) { label=first; note=second; }
        };
        result::Status main() {
            using auto original=list<Row>();
            {
                using auto name=text::concat("北\0","🍐")?;
                original.append(Row(Label(name.view(),4),"一"))?;
                original.append(Row(Label("南",7),"二"))?;
                original.append(Row(Label("西",9),"三"))?;
            }
            auto selected=original[-3:-1];
            original[0]=Row(Label("更新",8),"四");
            original.clear();
            for(auto item in selected) {
                println(item.label.value);
                println(item.label.count);
                println(item.note);
            }
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "北\0🍐\n4\n一\n南\n7\n二\n")

    def test_list_reattaches_original_items_after_injected_storage_errors(self):
        source = '''
        result::Status main() {
            using auto values=list([1,2,3])?;
            println(OPERATION.is_ok());
            for(auto value in values) { println(value); }
            values.insert(1,8)?;
            println(values.pop(1)?);
            for(auto value in values) { println(value); }
            return result::success();
        }
        '''
        original_call = system.SystemServices._buffer_call
        for operation, fail in (
            ("values.insert(1,9)", system._BUFFER_COPY),
            ("values.insert(1,9)", system._BUFFER_WRITE_CELLS),
            ("values.pop(1)", system._BUFFER_RESIZE),
        ):
            with self.subTest(operation=operation, injected_opcode=fail):
                pending = True

                def fail_once(services, memory, arguments):
                    nonlocal pending
                    if pending and arguments[0] == fail:
                        pending = False
                        return -1
                    return original_call(services, memory, arguments)

                with patch.object(system.SystemServices, "_buffer_call", fail_once):
                    self.assertEqual(execute(source.replace("OPERATION", operation)), "false\n1\n2\n3\n8\n1\n2\n3\n")
                self.assertFalse(pending)

    def test_comprehension_filters_and_maps_once_and_keeps_inferred_tuple_fields(self):
        output = execute('''
        int predicates;
        int mapped;
        bool keep(int n) { predicates++; return n%3==0; }
        real transform(int n) { mapped++; return n+0.25; }
        result::Status main() {
            using auto values=[transform(n) for n in range(-8,10) if keep(n)];
            using auto empty=[transform(n) for n in range(0) if keep(n)];
            for(auto row in values) { println(row); }
            println(len(empty));
            auto [n, check, label]=triple(predicates,mapped,"count");
            println(f"{label}:{n}:{check}");
            return result::success();
        }
        ''')
        keep = [n for n in range(-8, 10) if n % 3 == 0]
        self.assertEqual(output.splitlines(), [*(str(number + 0.25) for number in keep), "0", "count:18:6"])

    def test_real_sort_orders_nan_after_ordinary_values_in_either_direction(self):
        source = '''
        result::Status main() {
            real nan=0.0/0.0;
            using auto values=list([nan,3.0,-1.0,0.0,nan,1.25])?;
            using auto reversed=values.sorted(reverse=true)?;
            values.sort()?;
            for(auto value in values) {
                if(value!=value) { println("nan"); }
                else { println(value); }
            }
            for(auto value in reversed) {
                if(value!=value) { println("nan"); }
                else { println(value); }
            }
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "-1\n0\n1.25\n3\nnan\nnan\n3\n1.25\n0\n-1\nnan\nnan\n")

    def test_text_sort_matches_python_and_preserves_independent_owners(self):
        code, expected = text_sort_program()
        self.assertEqual(execute(code), expected)

    def test_text_sort_keeps_original_order_after_failed_reorder(self):
        source = '''
        result::Status main() {
            using auto words=list(["z","m","a","n"])?;
            println(words.sort().is_ok());
            using auto before=words.join("|")?;
            println(before.view());
            words.sort()?;
            using auto after=words.join("|")?;
            println(after.view());
            return result::success();
        }
        '''
        original_call = system.SystemServices._buffer_call
        writes = 0

        def fail_first_sort_write(services, memory, arguments):
            nonlocal writes
            if arguments[0] == system._BUFFER_WRITE_CELLS:
                writes += 1
                if writes == 2:
                    return -1
            return original_call(services, memory, arguments)

        with patch.object(system.SystemServices, "_buffer_call", fail_first_sort_write):
            self.assertEqual(execute(source), "false\nz|m|a|n\na|m|n|z\n")
        self.assertGreater(writes, 2)

    def test_array_ranges_match_python_and_write_through_to_the_source(self):
        code, expected = array_range_program()
        self.assertEqual(execute(code), expected)

    def test_array_range_diagnostics_preserve_readonly_and_integer_bounds(self):
        cases = (
            ("int update(const int a[]){auto view=a[1:];view[0]=3;return 0;}",
             "read-only"),
            ("int main(){auto a=[1,2];auto view=a[0:1.5];return len(view);}",
             "slice bounds require integers"),
            ("int main(){int a[3][2];auto view=a[0:2];return len(view);}",
             "slice requires a one-dimensional array"),
            ("int main(){auto a=[1,2];return a[1:][0.5];}",
             "array indices require integers"),
            ('int main(){auto a=[1,2];return a[1:][u8"wrong"];}',
             "array indices require integers"),
            ("int main(){auto a=[1,2];return len(a[1:][0.5:1]);}",
             "slice bounds require integers"),
        )
        for source, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(SourceError, message):
                execute(source)


if __name__ == "__main__":
    unittest.main()
