"""Regression coverage for Y source ergonomics and runtime libraries."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from json import dumps
from pathlib import Path
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from src.api_docs import main as docs_main
from src.artifacts import work_directory
from src.cli import compile_source
from src.frontend.preprocessor import SourceError
from src.vm.runner import Runner

ROOT = Path(__file__).resolve().parents[1]


def execute(source, path=ROOT / "new-usability.y", *, program_args=(), stdin=None):
    result = StringIO()
    Runner(verbose=False, stdin=stdin, stdout=result,
           program_args=program_args).RUN(compile_source(path, source_text=source))
    return result.getvalue()


OPTION_BINDINGS_PROGRAM = '''
int reads;
option::Option<int> sample(int value) {
    reads++;
    if(value<0) { return option::none<int>(); }
    return option::some(value);
}
int guarded(int value) {
    guard let present=sample(value) else { return -1; }
    return present;
}
bool selected(int value) {
    if let present=sample(value) { return present>0; }
    elif(value==-5) { return true; }
    else { return false; }
}
result::Result<option::Option<int>> checked(int code) {
    if(code<0) { return result::err<option::Option<int>>(code); }
    return result::ok(sample(code));
}

result::Status main() {
    int value=77;
    if let value=sample(9) { println(value); } else { println("unexpected"); }
    if let value=sample(-1) { println("unexpected"); } elif(value>0) { println(value); }
    if let value=sample(-1) { println("unexpected"); }
    if let zero=sample(0) { println(zero); } else { println("unexpected"); }
    if let flag=option::some(false) { println(flag); } else { println("unexpected"); }
    println(value);
    println(guarded(-1));
    println(guarded(4));
    println(selected(-5));
    println(selected(-2));
    println(reads);

    try {
        if let present=checked(-7)? { println("unexpected"); }
    } catch(result::Error error) {
        println(error.code);
    }
    if let word=option::some("梨🍐") { println(word); }
    return result::success();
}
'''
OPTION_BINDINGS_OUTPUT = "9\n77\n0\nfalse\n77\n-1\n4\ntrue\nfalse\n8\n-7\n梨🍐\n"

LET_TEXT_ARRAYS_PROGRAM = r'''
int size(const text values[]) { return len(values); }

int main() {
    let names=["零", "甲和乙", "", u8"梨🍐"];
    let table=[["A", "乙长"], ["🍐", "H\0e"]];
    auto legacy=["a", "b"];
    println(size(names));
    println(names[1]);
    println(len(names[2]));
    println(names[3]);
    println(table[0][1]);
    println(len(table[1][1]));
    println(len(legacy[0]));
    return 0;
}
'''
LET_TEXT_ARRAYS_OUTPUT = "4\n甲和乙\n0\n梨🍐\n乙长\n3\n2\n"


class UsabilityTests(unittest.TestCase):
    def test_optional_bindings_are_scoped_and_handle_absence_and_presence(self):
        self.assertEqual(execute(OPTION_BINDINGS_PROGRAM), OPTION_BINDINGS_OUTPUT)

    def test_if_let_bindings_are_read_only_and_do_not_escape_the_success_branch(self):
        cases = (
            ("if let value=option::some(1){value=3;}", "cannot assign to a read-only value"),
            ("if let value=option::some(1){}return value;", "undefined variable 'value'"),
            ("if let value=option::none<int>(){}else{println(value);}", "undefined variable 'value'"),
        )
        for statement, message in cases:
            with self.subTest(statement=statement), self.assertRaisesRegex(SourceError, message):
                execute("int main(){" + statement + "return 0;}")

    def test_optional_binding_releases_temporary_owned_text_but_keeps_an_existing_owner(self):
        source = '''
        result::Status main() {
            auto table={"pear":"梨🍐"};
            using auto saved=table.get("pear")?;
            if let raw=saved { if(raw?!="梨🍐") { return result::failure_with(-2,"wrong text"); } }
            println(saved.is_some());
            println("before");
            for(int i=0;i<64;i++) {
                if let raw=table.get("pear")? {
                    if(raw?!="梨🍐") { return result::failure_with(-2,"wrong text"); }
                    if(i%2==0) { continue; }
                }
                guard let raw=table.get("pear")? else { return result::failure_with(-1,"no text"); }
                if(raw?!="梨🍐") { return result::failure_with(-2,"wrong text"); }
            }
            println("after");
            println(saved.value()?);
            return result::success();
        }
        '''
        original = Runner._find_text
        live = {}

        def track(handle, instructions, owners):
            value = original(handle, instructions, owners)
            if value is not None and value.value in {"before", "after"}:
                live.setdefault(value.value, len(owners))
            return value

        with patch.object(Runner, "_find_text", staticmethod(track)):
            self.assertEqual(execute(source), "true\nbefore\nafter\n梨🍐\n")
        self.assertEqual(live["before"], live["after"])

    def test_let_arrays_treat_plain_text_literals_as_elements_and_keep_legacy_auto_arrays(self):
        self.assertEqual(execute(LET_TEXT_ARRAYS_PROGRAM), LET_TEXT_ARRAYS_OUTPUT)
        with self.assertRaisesRegex(SourceError, "cannot assign to a read-only value"):
            execute('int main(){let words=["a","long"];words[0]="b";return 0;}')

    def test_explicit_generics_use_the_default_standard_library_and_allow_local_shadowing(self):
        self.assertEqual(execute('''
            namespace local {
                int sum<T:plain>(T value) { return 31; }
                int read() { return sum<int>(2); }
            }
            class Calculator {
                int sum<T:plain>(T value) { return 32; }
            };
            result::Status main() {
                println(local::read());
                Calculator calculator;
                println(calculator.sum<int>(3));
                println(sum<real>([1.25,2.5]));
                auto values=list<int>([4,5])?;
                println(values.sum());
                auto label=pair<text,int>("梨",7);
                println(label.first);
                println(label.second);
                auto paired=zip<int,real>([],[1.5])?;
                println(len(paired));
                return result::success();
            }
        '''), "31\n32\n3.75\n9\n梨\n7\n0\n")
        self.assertEqual(execute('''
            int min<T:plain>(T value) { return 33; }
            int main() { println(min<int>(4)); return 0; }
        '''), "33\n")

    def test_data_class_print_works_without_standard_io_import(self):
        source = '''
            data class Reading { text label; bool ready; real value; };
            int main() {
                let item=Reading("湿度🍐",true,1.25);
                item.print();
                return 0;
            }
        '''
        self.assertEqual(execute(source), "Reading(label=湿度🍐, ready=true, value=1.25)\n")

    def test_default_println_and_legacy_stdio_keep_each_usable_signature(self):
        self.assertEqual(execute('println();println(false);io::println();'), "\nfalse\n\n")
        self.assertEqual(execute('void println(int value){outnum(value+10);}println(2);'), "12")
        source = """
            #include <stdio.y>
            namespace local {
                void println(int value) { outnum(value+1); out(10); }
                void report() { println(20); }
            }
            void own(int value) { outnum(value+2); out(10); }
            void indirect() { auto println=&own; println(30); }
            result::Status main() {
                println();
                println_int(7);
                println(false);
                println("梨🍐");
                println(3.25);
                println(f"{2}/{3}");
                local::report();
                indirect();
                return result::success();
            }
        """
        self.assertEqual(execute(source), "\n7\nfalse\n梨🍐\n3.25\n2/3\n21\n32\n")

    def test_readonly_and_guard_diagnostics(self):
        cases = [
            ('int main(){let name="old";name+="new";return 0;}', "read-only value"),
            ('int main(){let a=[2];a[0]=1;return 0;}', "read-only value"),
            ('int main(){guard(true) else {println(1);}return 0;}', "guard else must end"),
            ('int main(){int a=1;int b=2;a,b=2;return 0;}', "one value per target"),
        ]
        for source, detail in cases:
            with self.subTest(source=source), self.assertRaisesRegex(SourceError, detail):
                execute(source)

    def test_parallel_evaluation_copy_and_variadic_calls(self):
        source = '''
        data class User { text name; int level; };
        T sum<T:numeric>(T... values){
            T output=0;
            for(auto value in values){output+=value;}
            return output;
        }
        int tick(ref int position){position++;return position;}
        int main(){
            int i=0;int left=3;int right=4;
            left,right=tick(&i),tick(&i);
            let u=User("Lin",left);
            auto v=u.copy(level=right);
            int values[3]=[1,2,3];
            println(f"{v.name}:{u.level}:{v.level}:{i}");
            println(sum(...values));
            println(sum<int>());
            println(sum<real>(1.5,2.5));
            return 0;
        }'''
        self.assertEqual(execute(source), "Lin:1:2:2\n6\n0\n4\n")

    def test_result_discard_warns_at_the_call_site(self):
        diagnostics = []
        compile_source(ROOT / "new-usability.y", source_text='''
        must_use int read(){return 4;}
        result::Status success(){return result::success();}
        int main(){
            read();
            discard read();
            success();
            discard success();
            return 0;
        }''', warning_handler=lambda *record: diagnostics.append(record))
        self.assertEqual([record[1] for record in diagnostics], [5, 7])
        self.assertIn("must_use", diagnostics[0][3])
        self.assertIn("discarded Result", diagnostics[1][3])

    def test_slice_views_mutate_input_and_use_positive_width(self):
        source = '''
        int main(){
            auto values=[1,2,3,4,5];
            for(auto i,auto part in values.chunks(2)){
                part[0]+=i;
                println(len(part));
            }
            for(auto part in windows(slice(values,1,4),3)){println(part[1]);}
            int zero=0;
            for(auto part in values.windows(zero)){println(99);}
            return 0;
        }'''
        self.assertEqual(execute(source), "2\n2\n1\n4\n4\n")

    def test_embed_tracks_resources_and_rejects_parent_paths(self):
        with work_directory("yc-embedding-") as directory:
            resource = directory / "file.dat"
            path = directory / "main.y"
            source = '#embed Payload "file.dat"\nimport std.bytes;\nresult::Status main(){auto payload=Payload;println(payload.get(0)?);return result::success();}'
            resource.write_bytes(b"A")
            first = compile_source(path, source_text=source, cache_dir=directory / "cache")
            resource.write_bytes(b"B")
            second = compile_source(path, source_text=source, cache_dir=directory / "cache")
            self.assertNotEqual(first, second)
            with self.assertRaisesRegex(SourceError, "within the source directory"):
                compile_source(path, source_text='#embed Payload "../file.dat"\n')

    def test_reexports_extensions_and_html_docs(self):
        with work_directory("yc-api-") as directory:
            (directory / "yproject.toml").write_text(
                '[project]\nsource="main.y"\n[modules]\nprovider="provider.y"\nfacade="facade.y"\n',
                encoding="utf-8")
            (directory / "provider.y").write_text(
                "/// Doubles <input>.\nexport int double_value(int x){return x*2;}\nint private_fn(){return 3;}\n",
                encoding="utf-8")
            (directory / "facade.y").write_text(
                "import provider as p;\nexport use p::double_value as twice;\n", encoding="utf-8")
            path = directory / "main.y"
            path.write_text("import facade as api;\nuse extension api::twice;\nint value=21;println(value.twice());",
                            encoding="utf-8")
            self.assertEqual(execute(path.read_text(encoding="utf-8"), path), "42\n")
            html = directory / "api.html"
            self.assertEqual(docs_main(["--project", str(directory), "-o", str(html)]), 0)
            contents = html.read_text(encoding="utf-8")
            self.assertIn("Doubles &lt;input&gt;.", contents)
            self.assertIn("twice", contents)
            self.assertNotIn("private_fn", contents)

    def test_subprocess_passes_arguments_verbatim_and_truncates(self):
        python = dumps(sys.executable)
        source = rf'''
        import std.process as process;
        import std.text as strings;
        result::Status main(){{
            text argv[5]=[{python},"-I","-c","import sys; print(sys.argv[1]); sys.stderr.write('error'); sys.exit(7)","a b\"c"];
            using auto job=process::run(argv,10000,4)?;
            using auto outtext=strings::from_utf8(job.stdout()?)?;
            using auto errtext=strings::from_utf8(job.stderr()?)?;
            println(job.status());
            println(job.stdout_truncated());
            println(job.stderr_truncated());
            println(outtext.view());
            println(errtext.view());
            return result::success();
        }}'''
        self.assertEqual(execute(source), '7\ntrue\ntrue\na b"\nerro\n')

    def test_http_response_is_consumed_a_chunk_at_a_time(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                data = self.headers["X-Name"].encode() + b":" + data
                self.send_response(201)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                source = f'''
                import std.http as http;
                import std.bytes as bytes;
                import std.text as strings;
                result::Status main(){{
                    using auto reply=http::post("http://127.0.0.1:{server.server_port}/",b"123","X-Name: xy")?;
                    using auto buffer=bytes::allocate(3)?;
                    println(reply.status());
                    using auto size=reply.header("content-length")?;
                    println(size.value()?);
                    using auto missing=reply.header("X-Missing")?;
                    println(missing.is_some());
                    int count=reply.read(buffer.view())?;
                    while(count>0){{
                        using auto part=strings::from_utf8(buffer.view().slice(0,count)?)?;
                        println(part.view());
                        count=reply.read(buffer.view())?;
                    }}
                    return result::success();
                }}'''
                self.assertEqual(execute(source), "201\n6\nfalse\nxy:\n123\n")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
