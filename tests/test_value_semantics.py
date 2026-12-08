"""Exercise interactions of ownership, error handling, and inferred value types."""

from pathlib import Path
from io import StringIO
import unittest
from unittest.mock import patch

from src.cli import compile_source
from src.frontend.preprocessor import SourceError
from src.vm.runner import Runner
from tests.test_usability import execute


ROOT = Path(__file__).resolve().parents[1]

FREE_FUNCTION_FALLBACK_PROGRAM = '''
namespace score {
    int adjust(int value) { return value+10; }
    int adjust(bool value) { return 20; }
    auto adjust(auto value) { return value; }

    auto later() { return adjust(sample()); }
    auto sample() { return 1.25; }
}
int main() {
    println(score::adjust(2));
    println(score::adjust(value=true));
    println(score::adjust(2.5));
    println(score::adjust("梨🍐"));
    println(score::adjust<real>(3.5));
    println(score::later());
    return 0;
}
'''
FREE_FUNCTION_FALLBACK_OUTPUT = "12\n20\n2.5\n梨🍐\n3.5\n1.25\n"

TEXT_DEFAULTS_PROGRAM = r'''
    int evaluated;
    text omitted_tail() { evaluated++; return "默认"; }
    void report(text first="首\0🍐",text last=omitted_tail()) {
        println(first+":"+last);
    }
    void repeat_argument(text first="甲",text next=first) {
        println(first+"/"+next);
    }
    class Reporter {
        void run(text title="类方法") { println(title); }
    };
    int main() {
        report();
        report(last="后");
        report(last="B",first="A");
        report("","");
        println(evaluated);
        repeat_argument();
        repeat_argument("乙");
        Reporter reporter;
        reporter.run();
        auto invoke=&report;
        invoke("G","H");
        println(evaluated);
        return 0;
    }
'''
TEXT_DEFAULTS_OUTPUT = "首\0🍐:默认\n首\0🍐:后\nA:B\n:\n1\n甲/甲\n乙/乙\n类方法\nG:H\n1\n"

COMPUTED_DEFAULTS_PROGRAM = '''
    int seen;
    void observe(text value) {
        assert (value == "甲梨" || value == "桃");
        seen++;
    }
    int length(text prefix="甲",text generated=prefix+"梨") {
        defer observe(generated);
        text another=prefix+"旁";
        return len(generated)*10+len(another);
    }
    result::Result<int> bad_default() { return result::err<int>(-9); }
    result::Result<int> read(text prefix="甲",text generated=prefix+"梨",int mode=bad_default()?) {
        defer observe(generated);
        return result::ok<int>(len(generated));
    }
    int main() {
        int total=0;
        for(int i=0;i<120;i++) {
            if(i%2==0) { total+=length(); }
            else { total+=length("乙","桃"); }
        }
        println(total);
        int errors=0;
        for(int i=0;i<30;i++) { errors+=read().error().code; }
        println(errors);
        println(read(mode=1).value());
        println(seen);
        return 0;
    }
'''
COMPUTED_DEFAULTS_OUTPUT = "2040\n-270\n2\n121\n"


class ValueSemanticsTests(unittest.TestCase):
    def test_free_function_overloads_fall_back_to_a_same_name_generic(self):
        self.assertEqual(execute(FREE_FUNCTION_FALLBACK_PROGRAM), FREE_FUNCTION_FALLBACK_OUTPUT)

    def test_generic_function_does_not_mask_ordinary_ambiguity_or_an_inner_namespace(self):
        samples = (
            ("int count(int item,int tail=0){return 1;} int count(int item,bool tail=false){return 2;}"
             "auto count(auto item){return item;} int main(){return count(1);}", "ambiguous overload"),
            ("auto count(auto item){return item;}"
             "namespace local {int count(int item){return 1;} int count(bool item){return 2;}"
             "real inspect(){return count(1.5);}} int main(){return 0;}", "no matching overload"),
        )
        for source, message in samples:
            with self.subTest(message=message), self.assertRaisesRegex(SourceError, message):
                execute(source)

    def test_text_defaults_preserve_nul_named_values_and_earlier_arguments(self):
        self.assertEqual(execute(TEXT_DEFAULTS_PROGRAM), TEXT_DEFAULTS_OUTPUT)

    def test_string_literal_is_only_a_default_for_text_parameters(self):
        for kind in ("int", "real", "bool"):
            program = f'void run({kind} value="abc"){{}} run();'
            with self.subTest(kind=kind), self.assertRaisesRegex(SourceError, "default arguments require scalar"):
                compile_source(ROOT / "invalid-string-default.y", source_text=program)

    def test_computed_defaults_live_through_defer_and_release_on_every_exit(self):
        output = StringIO()
        runner = Runner(verbose=False, stdout=output)
        acquire = runner._own_text
        peak = 0
        allocations = 0

        def observe(value, owners):
            nonlocal peak, allocations
            peak = max(peak, len(owners) + 1)
            allocations += 1
            return acquire(value, owners)

        ir = compile_source(ROOT / "computed-defaults.y", source_text=COMPUTED_DEFAULTS_PROGRAM)
        with patch.object(runner, "_own_text", side_effect=observe):
            runner.RUN(ir)
        self.assertEqual(output.getvalue(), COMPUTED_DEFAULTS_OUTPUT)
        self.assertEqual(allocations, 211)
        self.assertEqual(peak, 2)

    def test_computed_parameter_defaults_cannot_escape_as_borrowed_text(self):
        source = 'text escape(text first="甲",text generated=first+"梨"){return generated;}'
        with self.assertRaisesRegex(SourceError, "cannot return a view"):
            compile_source(ROOT / "escape-computed-default.y", source_text=source)

    def test_chained_propagation_checks_context_and_requires_owned_temporaries_to_be_bound(self):
        cases = (
            (
                'int f(){return result::ok(pair(1,2))?.first;}',
                "requires a try block or a function with an explicit Result return type",
            ),
            (
                'result::Status f(){auto label=text::concat("甲","乙")?.view();return result::success();}',
                "bind the resource with using before continuing a",
            ),
            (
                'result::Status f(){auto x=result::ok(1)?.bad();return result::success();}',
                "field or index access requires an object or array result",
            ),
        )
        for source, diagnostic in cases:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, diagnostic):
                compile_source(ROOT / "chain-check.y", source_text=source)

    def test_return_analysis_rejects_reachable_exits_without_a_value(self):
        cases = (
            "bool f(){while(false){return true;}}",
            "bool f(int n){while(true){if(n){break;} return true;}}",
            "bool f(){while(true){break;return true;}}",
            "bool f(int n){do{if(n){continue;}return true;}while(false);}",
            "bool f(int n){switch(n){case 0:return true;}}",
            "bool f(int n){switch(n){case 0:break;return true;default:return false;}}",
            "bool f(int n){try{return true;}catch(result::Error error){n++;}}",
            "bool f(int n){for(int i=0;i<n;i++){return true;}}",
        )
        for source in cases:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, "must return a bool on every path"):
                compile_source(ROOT / "return-check.y", source_text=source)

    def test_resource_and_defer_cleanup_are_ordered_on_each_kind_of_exit(self):
        source = '''
        class Lease {
            int identity;
            void init(int id) { identity=id; }
            void close() { println(f"close:{identity}"); }
        };
        void marker(int id) { println(f"defer:{id}"); }
        result::Status attempt(int mode) {
            using auto outer=Lease(1);
            defer marker(1);
            try {
                using auto inner=Lease(2);
                defer marker(2);
                if(mode==1) { return result::success(); }
                if(mode==2) { return result::failure_with(-21,"explicit"); }
                if(mode==3) { result::failure_with(-31,"propagated")?; }
                for(auto turn in range(3)) {
                    using auto item=Lease(3+turn);
                    defer marker(3+turn);
                    if(turn==0) { continue; }
                    if(turn==1) { break; }
                }
                println("inner completed");
            } catch(result::Error failure) {
                println(f"caught:{failure.code}:{failure.message}");
            }
            println("outer completed");
            return result::success();
        }
        int main() {
            for(auto mode in range(4)) {
                println(f"mode:{mode}");
                auto status=attempt(mode);
                if(status.is_ok()) { println("ok"); }
                else { println(status.error().code); }
            }
            return 0;
        }
        '''
        expected = [
            "mode:0", "defer:3", "close:3", "defer:4", "close:4", "inner completed",
            "defer:2", "close:2", "outer completed", "defer:1", "close:1", "ok",
            "mode:1", "defer:2", "close:2", "defer:1", "close:1", "ok",
            "mode:2", "defer:2", "close:2", "defer:1", "close:1", "-21",
            "mode:3", "defer:2", "close:2", "caught:-31:propagated", "outer completed", "defer:1", "close:1", "ok",
        ]
        self.assertEqual(execute(source).splitlines(), expected)

    def test_named_and_default_arguments_evaluate_once_in_written_order(self):
        source = '''
        int next(ref int counter) { counter++; return counter; }
        int combine(int first,int second=first+20,int third=second+100) { return first+10*second+100*third; }
        real combine(real first,real second) { return first+second; }
        int main() {
            int counter=0;
            println(combine(third=next(&counter),first=next(&counter)));
            println(counter);
            println(combine(first=next(&counter),second=next(&counter)));
            println(counter);
            println(combine(1.25,second=2.5));
            println(counter);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "322\n2\n10443\n4\n3.75\n4\n")

    def test_named_generic_calls_only_check_omitted_defaults(self):
        source = '''
        int events;
        int tick(int value) { events=events*10+value; return value; }
        T combine<T>(T first=tick(1), T middle=unavailable<T>(), T last=tick(3)) {
            return first*100+middle*10+last;
        }
        int main() {
            outnum(combine(middle=tick(2),last=tick(4))); out("\\n");
            outnum(events); out("\\n"); events=0;
            outnum(combine(middle=tick(5),first=tick(6))); out("\\n");
            outnum(events); out("\\n"); events=0;
            outnum(combine(last=tick(7),middle=tick(8),first=tick(9))); out("\\n");
            outnum(events); out("\\n");
            return 0;
        }
        '''
        self.assertEqual(execute(source), "124\n241\n653\n563\n987\n789\n")

    def test_sparse_named_generic_defaults_cross_presence_mask_words(self):
        parameters = [
            f"T p{index}={index + 1}" if index != 32 else "T p32=unavailable()"
            for index in range(66)
        ]
        source = f'''
        T read<T>({",".join(parameters)}) {{ return p0+p32+p63+p64+p65; }}
        int main() {{
            outnum(read(p64=200,p32=30,p63=100)); out(10);
            outnum(read(p65=600,p0=400,p32=300)); out(10);
            return 0;
        }}
        '''
        self.assertEqual(execute(source), "397\n1429\n")

    def test_named_auto_constructor_skips_a_supplied_parameter_default(self):
        source = '''
        class Reading {
            int value;
            void init(auto bias=2, auto input=unavailable<int>()) { value=bias+input; }
        };
        int main() {
            auto inferred=Reading(input=40);
            outnum(inferred.value);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "42")

    def test_used_explicit_generic_default_retains_its_type_and_integer_arguments(self):
        source = '''
        int visits;
        T record<T,N:int>() { visits++; T value=N; return value; }
        T reading<T,N:int>(T value=record<T,(N+1)>()) { return value; }
        int main() {
            outnum(reading<real,4>(value=1.25)); out(32); outnum(visits); out(10);
            outnum(reading<real,4>()); out(32); outnum(visits); out(10);
            outnum(reading<real,4>(value=2.75)); out(32); outnum(visits); out(10);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "1.25 0\n5 1\n2.75 1\n")

    def test_deferred_explicit_method_default_retains_class_template_bindings(self):
        source = '''
        namespace model {
            T seed<T,K:int>() { T value=K; return value; }
            class Window<T,N:int> {
                U read<U=T>(U value=seed<U,(N+1)>()) const { return value; }
            };
        }
        int main() {
            model::Window<real,4> window;
            outnum(window.read<real>()+0.25); out(32);
            outnum(window.read(value=2.5));
            return 0;
        }
        '''
        self.assertEqual(execute(source), "5.25 2.5")

    def test_generic_class_ordinary_method_ignores_a_supplied_default(self):
        declaration = '''
        class Box<T> {
            T read(T value=unavailable<T>()) const { return value; }
        };
        '''
        valid = declaration + 'int main(){Box<int> box;outnum(box.read(value=42));return 0;}'
        self.assertEqual(execute(valid), "42")
        omitted = declaration + 'int main(){Box<int> box;outnum(box.read());return 0;}'
        with self.assertRaisesRegex(SourceError, "unknown generic function 'unavailable'") as rejected:
            execute(omitted)
        self.assertEqual(rejected.exception.line, 3)

    def test_generic_class_ordinary_method_default_uses_its_own_specialization_and_scope(self):
        source = '''
        int visits;
        namespace model {
            T seed<T,N:int>() { visits=visits*10+N; T value=N; return value; }
            class Window<T,N:int> {
                private T read(T value=seed<T,(N+1)>(),int extra=unavailable<int>()) const {
                    return value+extra;
                }
                T show(int extra) const { return this.read(extra=extra); }
                T showExplicit(T value,int extra) const { return this.read(value=value,extra=extra); }
            };
        }
        int main() {
            model::Window<int,2> first; model::Window<real,3> second;
            outnum(first.show(1)); out(10); outnum(second.show(2)+0.25); out(10);
            outnum(first.showExplicit(10,1)); out(10); outnum(visits);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "4\n6.25\n11\n34")

    def test_generic_class_ordinary_overload_defaults_are_expanded_only_for_the_selected_method(self):
        source = '''
        class Reader<T> {
            T read(T value=unavailable<T>()) const { return value+10; }
            int read(bool value,int bonus=30) const { if (value) { return bonus; } return 0; }
            auto read(auto value,int offset=200) const { return value+offset; }
        };
        int main() {
            Reader<int> reader;
            outnum(reader.read(1)); out(10); outnum(reader.read(true)); out(10); outnum(reader.read(1.5));
            return 0;
        }
        '''
        self.assertEqual(execute(source), "11\n30\n201.5")

    def test_generic_class_ordinary_default_participates_in_matching_before_expansion(self):
        source = '''
        T seed<T>() { T value=42; return value; }
        class Reader<T> {
            T read(T value=seed<T>()) const { return value; }
            auto read(auto value=1.5) const { return value; }
        };
        int main() {
            Reader<int> reader;
            outnum(reader.read()); out(10); outnum(reader.read(1.5));
            return 0;
        }
        '''
        self.assertEqual(execute(source), "42\n1.5")

    def test_fixed_constructor_defaults_can_omit_a_named_slot_without_expanding_the_supplied_value(self):
        source = '''
        T base<T>() { T value=2; return value; }
        class Reading<T> {
            T value;
            void init(T bias=base<T>(), T input=unavailable<T>()) { value=bias+input; }
        };
        int main() {
            auto first=Reading<int>(input=40);
            auto second=Reading<real>(bias=0.25,input=1.5);
            outnum(first.value); out(10); outnum(second.value);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "42\n1.75")

    def test_fixed_method_sparse_defaults_cross_presence_mask_words(self):
        parameters = [f"T p{index}={index + 1}" if index != 32 else "T p32=unavailable<T>()"
                      for index in range(66)]
        source = f'''
        class Reader<T> {{
            T read({",".join(parameters)}) const {{ return p0+p32+p63+p64+p65; }}
        }};
        int main() {{
            Reader<int> reader;
            outnum(reader.read(p64=200,p32=30,p63=100)); out(10);
            outnum(reader.read(p65=600,p0=400,p32=300));
            return 0;
        }}
        '''
        self.assertEqual(execute(source), "397\n1429")

    def test_fixed_method_declared_default_still_requires_scalar_parameter(self):
        source = '''
        class Sample { int value; };
        class Reader<T> {
            int read(T value=unavailable<T>()) const { return 42; }
        };
        int main() { Reader<Sample> reader; Sample sample; outnum(reader.read(sample)); return 0; }
        '''
        with self.assertRaisesRegex(SourceError, "default arguments require scalar parameters") as rejected:
            execute(source)
        self.assertEqual(rejected.exception.line, 4)

    def test_fixed_method_defaults_keep_the_recursive_specialization_limit(self):
        source = '''
        class Ladder<T,N:int> {
            T read(T value=next<T,N>()) const { return value; }
        };
        T next<T,N:int>() { Ladder<T,(N+1)> step; return step.read(); }
        int main() { Ladder<int,0> start; outnum(start.read()); return 0; }
        '''
        with self.assertRaisesRegex(SourceError, "generic function 'next' expands recursively") as rejected:
            execute(source)
        self.assertEqual(rejected.exception.line, 3)

    def test_fixed_method_defaults_work_for_returned_receivers_and_defer(self):
        source = '''
        T seed<T>() { T value=42; return value; }
        class Task<T> {
            T answer(T value=seed<T>()) const { return value; }
            void show(T value=seed<T>()) const { outnum(value); }
        };
        Task<int> create() { return Task<int>(); }
        int main() {
            outnum(create().answer()); out(10);
            Task<int> task; defer task.show(); outnum(1);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "42\n142")

    def test_used_invalid_explicit_generic_default_reports_its_source(self):
        source = '''
        T pick<T>(T value=unavailable<T>()) { return value; }
        int main() { outnum(pick(value=42)); outnum(pick<int>()); return 0; }
        '''
        with self.assertRaisesRegex(SourceError, "unknown generic function 'unavailable'") as rejected:
            execute(source)
        self.assertEqual(rejected.exception.line, 2)

    def test_deferred_explicit_defaults_respect_recursive_specialization_limits(self):
        finite = '''
        T once<T>(T value=once<T>(42)) { return value; }
        int main() { outnum(once<int>()); return 0; }
        '''
        self.assertEqual(execute(finite), "42")
        expanding = '''
        T expand<T,N:int>(T value=expand<T,(N+1)>()) { return value; }
        int main() { outnum(expand<int,0>()); return 0; }
        '''
        with self.assertRaisesRegex(SourceError, "generic function 'expand' expands recursively"):
            execute(expanding)

    def test_auto_default_uses_the_overload_in_its_declaration_scope(self):
        source = '''
        int events;
        int adjust(real value) { return 999; }
        namespace model {
            int adjust(int value) { events=events*10+1; return value+10; }
            real adjust(real value) { events=events*10+2; return value+0.25; }
            auto measure(auto input=1.5, auto reading=adjust(value=input)) { return reading; }
        }
        int main() {
            outnum(model::measure()); out("\\n");
            outnum(model::measure(input=7)); out("\\n");
            outnum(model::measure(reading=13)); out("\\n");
            outnum(events); out("\\n");
            return 0;
        }
        '''
        self.assertEqual(execute(source), "1.75\n17\n13\n21\n")

    def test_overloaded_auto_defaults_keep_nested_generic_context_per_call(self):
        source = '''
        T seed<T>() { T value=4; return value; }
        int score(int value,int tag) { return value*10+tag; }
        real score(real value,real tag) { return value*10+tag+0.25; }
        auto read(auto tag,auto reading=score(tag=tag,value=seed())) { return reading; }
        int main() {
            outnum(read(tag=2)); out("\\n");
            outnum(read(tag=5.5)); out("\\n");
            outnum(read(tag=3)); out("\\n");
            return 0;
        }
        '''
        self.assertEqual(execute(source), "42\n45.75\n43\n")

    def test_auto_shape_and_value_copy_survive_forward_calls_and_mutations(self):
        source = '''
        class Point {
            int x;
            real y;
            void init(int first,real second) { x=first; y=second; }
            auto clone() { return this; }
        };
        auto choose(bool flag) {
            if(flag) { return [shifted(1),shifted(2)]; }
            return [shifted(3),shifted(4)];
        }
        int calls;
        auto shifted(int amount) { calls++; return Point(amount,amount+0.25); }
        int main() {
            auto values=choose(false);
            auto saved=values[0].clone();
            values[0].x=8;
            values[0].y=8.25;
            println(len(values));
            println(f"{saved.x}:{saved.y}");
            println(f"{values[0].x}:{values[0].y}");
            println(f"{values[1].x}:{values[1].y}");
            println(calls);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "2\n3:3.25\n8:8.25\n4:4.25\n2\n")

    def test_resource_copy_and_escaping_view_report_distinct_ownership_errors(self):
        cases = (
            (
                '''
                result::Result<text::OwnedText> retained() {
                    using auto value=text::concat("表","格")?;
                    auto copy=value;
                    return result::ok(copy);
                }
                ''',
                "managed resource",
            ),
            (
                '''
                result::Result<text> escape() {
                    using auto owned=text::concat("表","格")?;
                    return result::ok(owned.view());
                }
                ''',
                "borrow|view|scope",
            ),
        )
        for source, diagnostic in cases:
            program = source + "\nint main(){ return 0; }"
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, diagnostic) as problem:
                compile_source(ROOT / "ownership-contract.y", source_text=program)
            self.assertEqual(problem.exception.path.name, "ownership-contract.y")


class MethodFallbackTests(unittest.TestCase):
    READERS = '''
    class Reader {
        int read(int input) { return input+10; }
        auto read(auto input) { return input+0.25; }
    };
    '''

    def test_known_incompatible_method_argument_uses_the_generic(self):
        source = self.READERS + '''
        int main() {
            Reader reader;
            outnum(reader.read(input=1.5)); out(10);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "1.75\n")

    def test_forward_inferred_argument_uses_the_generic_after_resolution(self):
        source = self.READERS + '''
        auto first() {
            Reader reader;
            return reader.read(input=second());
        }
        auto second() { return 1.5; }
        int main() { outnum(first()); out(10); return 0; }
        '''
        self.assertEqual(execute(source), "1.75\n")

    def test_ordinary_method_return_anchors_recursive_auto_calls(self):
        source = self.READERS + '''
        auto first() {
            Reader reader;
            return reader.read(input=second());
        }
        auto second() {
            if (false) { return first(); }
            return 2;
        }
        int main() { outnum(first()); out(10); return 0; }
        '''
        self.assertEqual(execute(source), "12\n")

    def test_forward_caller_uses_a_type_from_an_independent_recursive_group(self):
        source = '''
        class Reader {
            int read(int input) { return input+10; }
            auto read(auto input) { return input+0.25; }
            real cycle(real input) { return input+0.5; }
            auto cycle(auto input) { return input+100; }
        };
        auto first() { Reader reader; return reader.read(input=second()); }
        auto second() { Reader reader; return reader.cycle(input=third()); }
        auto third() { if(false) { return second(); } return 2; }
        int main() { outnum(first()); return 0; }
        '''
        self.assertEqual(execute(source), "2.75")

    def test_several_ordinary_method_returns_can_anchor_one_recursive_expression(self):
        source = self.READERS + '''
        auto first() {
            Reader reader;
            return reader.read(input=reader.read(input=second()))+reader.read(input=third());
        }
        auto second() { if(false) { return first(); } return 2; }
        auto third() { if(false) { return first(); } return 4; }
        int main() { outnum(first()); return 0; }
        '''
        self.assertEqual(execute(source), "36")

    def test_ordinary_method_reference_argument_can_wait_for_recursive_type(self):
        source = '''
        class Reader {
            int read(const ref int input) { return input+10; }
            auto read(const ref auto input) { return input+0.25; }
        };
        auto first() {
            Reader reader;
            auto value=second();
            return reader.read(input=&value);
        }
        auto second() { if(false) { return first(); } return 2; }
        int main() { outnum(first()); return 0; }
        '''
        self.assertEqual(execute(source), "12")

    def test_later_inferred_ordinary_method_return_can_anchor_a_cycle(self):
        source = '''
        class Reader {
            auto first() { return this.read(input=this.second()); }
            auto second() { if(false) { return this.first(); } return 2; }
            auto read(int input) { return input+10; }
            auto read(auto input) { return input+0.25; }
        };
        int main() { Reader reader; outnum(reader.first()); return 0; }
        '''
        self.assertEqual(execute(source), "12")

    def test_ordinary_method_can_anchor_a_recursive_record_result(self):
        source = '''
        class Count { int value; void init(int n) { value=n; } };
        class Reader {
            Count read(int input) { return Count(input); }
            auto read(auto input) { return input+0.25; }
        };
        auto first() { Reader reader; return reader.read(input=second()); }
        auto second() { if(false) { return first().value; } return 2; }
        int main() { auto count=first(); outnum(count.value); return 0; }
        '''
        self.assertEqual(execute(source), "2")

    def test_known_argument_mismatch_skips_ordinary_while_another_type_is_pending(self):
        source = '''
        class Reader {
            int read(int a,int b) { return a+b+10; }
            auto read(auto a,auto b) { return a+b+0.25; }
        };
        auto first() {
            Reader reader;
            return reader.read(a=second(),b=1.5);
        }
        auto second() { return 2; }
        int main() { outnum(first()); return 0; }
        '''
        self.assertEqual(execute(source), "3.75")

    def test_lone_ordinary_method_preserves_its_existing_scalar_conversions(self):
        source = '''
        T seed<T>() { T value=3; return value; }
        int identity(int value) { return value; }
        class Readings {
            real calibrate(real value) { return value+10.5; }
            auto calibrate(auto value) { return value+100; }
            int scale(int value) { return value+10; }
            auto scale(auto value) { return value+0.25; }
            int as_cell(int value) { return value!=0; }
            auto as_cell(auto value) { return 77; }
        };
        int main() {
            Readings examples;
            outnum(examples.calibrate(value=1)); out(10);
            outnum(examples.scale(value=1.5)); out(10);
            outnum(examples.scale(value=seed())); out(10);
            outnum(examples.as_cell(value=&identity)); out(10);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "11.5\n1.75\n13\n1\n")

    def test_multiple_ordinary_methods_precede_named_generic_defaults(self):
        source = '''
        class Summary {
            int measure(int value, int offset=4) { return value+offset; }
            real measure(real value, int offset=4) { return value+offset+0.25; }
            auto measure(auto other, auto adjustment=0.5) { return other+adjustment; }
            int weight(int value) { return value+10; }
            real weight(real value) { return value+0.25; }
            auto weight(auto value) { if(value) { return 100; } return 200; }
        };
        int main() {
            Summary values;
            outnum(values.measure(value=2)); out(10);
            outnum(values.measure(value=2.5)); out(10);
            outnum(values.measure(other=3)); out(10);
            outnum(values.weight(value=true)); out(10);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "6\n6.75\n3.5\n100\n")

    def test_reference_and_readonly_receivers_can_choose_a_compatible_generic_method(self):
        source = '''
        class Reading {
            int update(ref int value) { value+=2; return value; }
            auto update(ref auto value) { value+=0.25; return value; }
            int view(int value) { return value+100; }
            auto view(auto value) const { return value+200; }
        };
        int inspect(const ref Reading value) { return value.view(value=1); }
        int main() {
            Reading data;
            int count=2;
            real measured=1.5;
            outnum(data.update(value=&count)); out(10);
            outnum(data.update(value=&measured)); out(10);
            outnum(measured); out(10);
            outnum(data.view(value=1)); out(10);
            outnum(inspect(&data)); out(10);
            return 0;
        }
        '''
        self.assertEqual(execute(source), "4\n1.75\n1.75\n101\n201\n")

    def test_generic_method_fallback_preserves_a_function_value_argument(self):
        source = '''
        real transform(real value) { return value+1.25; }
        class Runner {
            int apply(text action) { return len(action); }
            auto apply(auto action,auto value=1.5) { return action(value); }
        };
        int main() {
            Runner runner;
            auto action=&transform;
            outnum(runner.apply(action=action));
            return 0;
        }
        '''
        self.assertEqual(execute(source), "2.75")

    def test_method_fallback_respects_visibility_and_receiver_constness(self):
        public = '''
        class Reader {
            private int read(int input) { return input+10; }
            auto read(auto input) { return input+0.25; }
        };
        int main() { Reader reader; outnum(reader.read(input=1)); return 0; }
        '''
        self.assertEqual(execute(public), "1.25")
        inaccessible = (
            '''
            class Reader {
                int read(int input) { return input+10; }
                private auto read(auto input) { return input+0.25; }
            };
            int main() { Reader reader; outnum(reader.read(input=1.5)); return 0; }
            ''',
            '''
            class Reader {
                int read(int input) const { return input+10; }
                auto read(auto input) { return input+0.25; }
            };
            int inspect(const ref Reader reader) { return reader.read(input=1.5); }
            int main() { Reader reader; outnum(inspect(&reader)); return 0; }
            ''',
        )
        for source in inaccessible:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, "use to_int or real_bits"):
                execute(source)

    def test_ordinary_method_ambiguity_does_not_choose_the_generic(self):
        source = '''
        class Readers {
            int read(int first,real last) { return 11; }
            int read(real last,int first) { return 13; }
            auto read(auto first,auto last) { return 15; }
        };
        int main() { Readers r; outnum(r.read(first=1,last=2.5)); return 0; }
        '''
        with self.assertRaisesRegex(SourceError, "ambiguous overload for 'Readers.read'"):
            execute(source)

    def test_incompatible_ordinary_methods_keep_their_diagnostics_without_a_generic(self):
        cases = (
            (
                'class C { int read(int value){return value;} };'
                'int main(){C r;outnum(r.read(value=1.5));return 0;}',
                "use to_int or real_bits to convert a real value to an integer",
            ),
            (
                'class C { int read(int value){return value;} real read(real value){return value;} };'
                'int main(){C r;outnum(r.read(value=true));return 0;}',
                "no matching overload for 'C.read'",
            ),
        )
        for source, diagnostic in cases:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, diagnostic):
                execute(source)

    def test_ordinary_variadic_packing_cannot_select_a_generic_array_signature(self):
        source = '''
        class Reader {
            int read(int... values) { return len(values); }
            auto read(const auto values[]) { return values[0]+0.25; }
        };
        int main() { Reader reader; outnum(reader.read(ARGUMENTS)); return 0; }
        '''
        self.assertEqual(execute(source.replace("ARGUMENTS", "1,2,3")), "3")
        with self.assertRaisesRegex(SourceError, "slice argument has the wrong element type"):
            execute(source.replace("ARGUMENTS", "1.5"))


if __name__ == "__main__":
    unittest.main()
