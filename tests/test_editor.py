"""Drive the language server through the same messages an editor sends."""

from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Thread, current_thread
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.artifacts import work_directory
from src.editor_protocol import MessageStream
from src.ir import MEMORY_SIZE, REGISTERS
from src.language_server import Document, LanguageServer
from src.vm.concurrency import ThreadServices
from src.vm.runtime_trace import RuntimeTrace


ROOT = Path(__file__).resolve().parents[1]


class EditorTests(unittest.TestCase):
    def test_module_names_and_exports_complete_in_unfinished_source(self):
        with work_directory("yc module editor ") as directory:
            project = Path(directory).resolve()
            (project / "yproject.toml").write_text('[modules]\nvalues="values.y"\n', encoding="utf-8")
            module = project / "values.y"
            module.write_text("int hidden(){return 2;}\nexport int scale(int n){return n*hidden();}\n",
                              encoding="utf-8")
            app = project / "main.y"
            uri = app.as_uri()
            server = LanguageServer(Mock())
            self.addCleanup(server.close)

            def query(operation, text, line, column):
                server.documents[uri] = Document(app, text, version=1)
                return operation({"textDocument": {"uri": uri}, "position": {"line": line, "character": column}})

            names = query(server.completion, "import val", 0, len("import val"))
            self.assertEqual([item["label"] for item in names["items"]], ["values"])
            draft = "import values as calc;\ncalc::"
            members = query(server.completion, draft, 1, len("calc::"))
            self.assertEqual([item["label"] for item in members["items"]], ["scale"])
            code = "import values as calc;\ncalc::scale(21);"
            definition = query(server.definition, code, 1, len("calc::sc"))
            self.assertEqual(definition["uri"], module.as_uri())
            self.assertEqual(definition["range"]["start"]["line"], 1)

    def test_managed_value_completes_methods_of_a_transitive_export(self):
        with work_directory("yc transitive editor ") as directory:
            project = Path(directory).resolve()
            (project / "yproject.toml").write_text('[modules]\nprovider="provider.y"\n', encoding="utf-8")
            (project / "provider.y").write_text(
                "import std.text as strings;\nimport std.result as result;\n"
                "export result::Result<strings::OwnedText> make() { return strings::decimal(42); }\n",
                encoding="utf-8",
            )
            source = (
                "import provider;\nimport std.result as result;\n"
                "result::Status main() {\n"
                "    using auto value = provider::make()?;\n"
                "    out(value.view());\n"
                "    return result::success();\n}\n"
            )
            path = project / "main.y"
            uri = path.as_uri()
            document = Document(path, source, version=1)
            server = LanguageServer(Mock())
            self.addCleanup(server.close)
            server.documents[uri] = document
            server.report(uri, document, document.revision, {path: source})
            self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
            position = {"textDocument": {"uri": uri}, "position": {"line": 4, "character": len("    out(value.")}}
            self.assertEqual([item["label"] for item in server.completion(position)["items"]], ["view"])
            definition = server.definition(position)
            self.assertTrue(definition["uri"].endswith("/lib/std_text.y"))
            names, _ = server.candidates(document, source.index("out(value"))
            self.assertFalse(any(name.startswith("std.text") for name in names))

    def test_default_println_has_signatures_and_definition(self):
        path = ROOT / "editor-default-println.y"
        uri = path.as_uri()
        source = "println(false);\n"
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        request = {"textDocument": {"uri": uri}, "position": {"line": 0, "character": 8}}
        signatures = server.signature_help(request)
        self.assertEqual(signatures["signatures"][signatures["activeSignature"]]["label"], "void println(bool value)")
        request["position"]["character"] = 4
        self.assertTrue(server.definition(request)["uri"].endswith("/lib/std_io.y"))

    def test_overloads_show_each_signature_and_navigate_to_the_selected_source(self):
        path = ROOT / "editor-overload.y"
        uri = path.as_uri()
        source = (
            'import std.io as io;\nio::println("文字");\nio::println(42);\n'
            'io::println(1.25);\nio::println(false);\nio::println();\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])

        def params(line, character):
            return {"textDocument": {"uri": uri}, "position": {"line": line, "character": character}}

        for line, parameters in ((1, "text value"), (2, "int value"), (3, "real value"), (4, "bool value"), (5, "")):
            label = f"void println({parameters})"
            matches = server.completion(params(line, len("io::print")))["items"]
            self.assertIn("5 overloads", [item["detail"] for item in matches])
            signature = server.signature_help(params(line, len("io::println(")))
            self.assertEqual(len(signature["signatures"]), 5)
            self.assertEqual(signature["signatures"][signature["activeSignature"]]["label"], label)
            definition = server.definition(params(line, len("io::print")))
            self.assertTrue(definition["uri"].endswith("/lib/std_io.y"))
            overload = server.hover(params(line, len("io::print")))
            self.assertEqual(overload["contents"]["value"], label)

    def test_live_method_help_follows_overload_selection_and_unfinished_scopes(self):
        with work_directory("yc method editor ") as directory:
            folder = Path(directory).resolve()
            app = folder / "main.y"
            library = folder / "reader.y"
            library.write_text(
                "class Reader {\n"
                "    int read(int value) { return value+10; }\n"
                "    auto read(auto value,int adjust=1) const { return value+0.25+adjust; }\n"
                "    int view(int value) { return value; }\n"
                "    bool view(bool value) const { return value; }\n"
                "    T view<T>(T value,int offset=0) const { return value; }\n"
                "    int readViaThis() const { return to_int(this.read(1)); }\n"
                "    private T hidden<T>(T value) const { return value; }\n"
                "    int hidden(int value) const { return value; }\n"
                "    real access() const { return this.hidden<real>(1.5); }\n"
                "};\n"
                "class Shelf { Reader reader; };\n"
                "class Factory { Reader make<T>(T seed) const { return Reader(); } };\n",
                encoding="utf-8",
            )
            prefix = '#include "reader.y"\n'
            source = (
                prefix
                + "real fromConst(const ref Reader reader) { return reader.read(1); }\n"
                "auto fromForward(Reader reader) { return reader.read(makeReal()); }\n"
                "auto makeReal() { return 1.5; }\n"
                "Reader makeReader() { return Reader(); }\n"
                "int main() {\n"
                "    Reader reader;\n"
                '    out("😀"); outnum(reader.read(2));\n'
                "    outnum(reader.read(1.5));\n"
                "    outnum(reader.view(false));\n"
                "    outnum(reader.view<real>(offset=5,value=1.5));\n"
                "    outnum(makeReader().read(1.5));\n"
                "    outnum(reader.hidden(2));\n"
                "    return 0;\n"
                "}\n"
                "real fromShelf(const ref Shelf shelf) { return shelf.reader.read(1); }\n"
                "real fromFactory(const ref Factory factory) { return factory.make<real>(1.5).read(1.5); }\n"
            )
            document = {"uri": app.as_uri()}
            process = subprocess.Popen([sys.executable, str(ROOT / "main.py"), "lsp"], cwd=folder,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            transport = MessageStream(process.stdout, process.stdin)
            incoming = Queue()

            def receive():
                for message in iter(transport.read, None):
                    incoming.put(message)

            thread = Thread(target=receive, daemon=True)
            thread.start()
            request = 0

            def send(method, params=None, *, respond=False):
                nonlocal request
                message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                if respond:
                    request += 1
                    message["id"] = request
                transport.send(message)
                if respond:
                    while (reply := incoming.get(timeout=10)).get("id") != request:
                        pass
                    self.assertNotIn("error", reply, reply)
                    return reply["result"]

            def diagnostics(version):
                while True:
                    message = incoming.get(timeout=10)
                    params = message.get("params", {})
                    if (message.get("method") == "textDocument/publishDiagnostics" and params.get("uri") == document["uri"]
                            and params.get("version") == version):
                        return params["diagnostics"]

            def query(method, text, row, column, target=document):
                character = len(text.splitlines()[row][:column].encode("utf-16-le")) // 2
                return send("textDocument/" + method, {
                    "textDocument": target, "position": {"line": row, "character": character},
                }, respond=True)

            def selected(text, row, receiver, label, declaration, *, parameter=0, target=document):
                line = text.splitlines()[row]
                name = line.index(receiver) + len(receiver)
                argument = line.index("(", name) + 1
                if parameter:
                    argument = line.index("=", argument) + 1
                signature = query("signatureHelp", text, row, argument, target)
                active = signature["signatures"][signature["activeSignature"]]
                self.assertEqual(active["label"], label)
                self.assertEqual(signature["activeParameter"], parameter)
                hover = query("hover", text, row, name + 1, target)
                self.assertEqual(hover["contents"]["value"], label)
                location = query("definition", text, row, name + 1, target)
                self.assertEqual(location["uri"], library.as_uri())
                self.assertEqual(location["range"]["start"]["line"], declaration)
                return signature

            generic = "auto read(auto value,int adjust=1) const"
            explicit = "T view<T>(T value,int offset=0) const"
            try:
                send("initialize", {"rootUri": folder.as_uri()}, respond=True)
                send("textDocument/didOpen", {"textDocument": document | {"version": 1, "text": source}})
                self.assertEqual(diagnostics(1), [])
                selected(source, 1, "reader.", generic, 2)
                selected(source, 2, "reader.", generic, 2)
                selected(source, 7, "reader.", "int read(int value)", 1)
                selected(source, 8, "reader.", generic, 2)
                selected(source, 9, "reader.", "bool view(bool value) const", 4)
                selected(source, 10, "reader.", explicit, 5, parameter=1)
                selected(source, 11, "makeReader().", generic, 2)
                selected(source, 12, "reader.", "int hidden(int value) const", 8)
                selected(source, 15, "shelf.reader.", generic, 2)
                selected(source, 16, "factory.make<real>(1.5).", generic, 2)
                library_text = library.read_text(encoding="utf-8")
                library_document = {"uri": library.as_uri()}
                selected(library_text, 6, "this.", generic, 2, target=library_document)
                selected(library_text, 9, "this.", "T hidden<T>(T value) const", 7, target=library_document)

                for version, (tail, label, declaration) in enumerate((
                    ("real sample(const ref Reader reader) { return reader.read(adjust=", generic, 2),
                    ("int main() { Reader reader; outnum(reader.view<real>(offset=", explicit, 5),
                ), start=2):
                    draft = prefix + tail
                    send("textDocument/didChange", {"textDocument": document | {"version": version},
                                                    "contentChanges": [{"text": draft}]})
                    self.assertEqual(diagnostics(version)[0]["message"], "invalid syntax")
                    signature = selected(draft, 1, "reader.", label, declaration, parameter=1)
                    self.assertEqual(len(signature["signatures"]), 1)

                draft = prefix + "int main() { Reader reader; outnum(reader.read(adjust="
                send("textDocument/didChange", {"textDocument": document | {"version": 4},
                                                "contentChanges": [{"text": draft}]})
                self.assertEqual(diagnostics(4)[0]["message"], "invalid syntax")
                signature = query("signatureHelp", draft, 1, len(draft.splitlines()[1]))
                self.assertEqual(len(signature["signatures"]), 2)
                self.assertEqual(signature["signatures"][signature["activeSignature"]]["label"], generic)
                self.assertEqual(signature["activeParameter"], 1)
                send("shutdown", respond=True)
                send("exit")
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                thread.join(timeout=5)
                process.stdin.close()
                process.stdout.close()
                error = process.stderr.read()
                process.stderr.close()
                self.assertEqual(error, b"")

    def test_diagnostics_reuses_its_syntax_tree_for_editor_symbols(self):
        path = ROOT / "editor-snapshot.y"
        uri = path.as_uri()
        for suffix in ("outnum(distance(2));", "unfinished("):
            with self.subTest(suffix=suffix):
                server = LanguageServer(Mock())
                try:
                    text = "int distance(int n){return n*2;}\n" + suffix
                    document = Document(path, text, version=1)
                    server.documents[uri] = document
                    server.report(uri, document, document.revision, {path: text})
                    with patch("src.language_server.source_symbols", side_effect=AssertionError("parsed twice")):
                        self.assertEqual([symbol.name for symbol in server.symbols(document)], ["distance"])
                    published = server.transport.send.call_args.args[0]
                    self.assertIs(bool(published["params"]["diagnostics"]), suffix == "unfinished(")
                finally:
                    server.close()

    def test_text_format_signature_describes_its_scalar_values(self):
        path = ROOT / "editor-text-format.y"
        uri = path.as_uri()
        line = '    using auto formatted=strings::format(u8"{} {} {}", 7, true, 0.25)?;'
        source = "import std.text as strings;\nresult::Status main(){\n" + line + "\nreturn result::success();\n}\n"
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document = Document(path, source, version=1)
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        signature = server.signature_help({"textDocument": {"uri": uri},
                                           "position": {"line": 2, "character": line.index("0.25")}})
        self.assertEqual(signature["signatures"][0]["parameters"],
                         [{"label": "text pattern"}, {"label": "values..."}])
        self.assertEqual(signature["activeParameter"], 1)

    def test_constructor_help_shows_range_forms_and_selects_the_active_one(self):
        path = ROOT / "editor-range.y"
        uri = path.as_uri()
        line = "auto values=iter::range(1, 5, 2);"
        source = "import std.iter as iter;\n" + line + "\n"
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document = Document(path, source, version=1)
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        signature = server.signature_help({"textDocument": {"uri": uri},
                                           "position": {"line": 1, "character": line.index("2")}})
        self.assertEqual([item["label"] for item in signature["signatures"]],
                         ["iter::range(int stop)", "iter::range(int start, int stop, int step=1)"])
        self.assertEqual((signature["activeSignature"], signature["activeParameter"]), (1, 2))

    def test_completion_offers_the_unused_names_in_a_literal_format_pattern(self):
        path = ROOT / "editor-named-format.y"
        uri = path.as_uri()
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        for line, names in (
            ('io::print_format(u8"🍎 {count} {color} {count}", count=4, co', ["color="]),
            ('io::print_format(pattern="{count} {color}", count=4, ', ["color="]),
            ('io::print_format("{{skipped}} {name}: {}", 42, na', ["name="]),
        ):
            with self.subTest(source=line):
                server.documents[uri] = Document(path, "import std.io as io;\n" + line, version=1)
                result = server.completion({"textDocument": {"uri": uri},
                                            "position": {"line": 1, "character": len(line.encode("utf-16-le")) // 2}})
                self.assertEqual([item["label"] for item in result["items"] if "filterText" in item], names)

    def test_signature_help_selects_the_parameter_by_name(self):
        path = ROOT / "editor-named-arguments.y"
        uri = path.as_uri()
        line = "outnum(compute(color=4, width=7));"
        source = "int compute(int width,int height=3,int color=0){return width+height+color;}\n" + line
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document = Document(path, source, version=1)
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        for value, parameter in (("4", 2), ("7", 0)):
            signature = server.signature_help({"textDocument": {"uri": uri},
                                               "position": {"line": 1, "character": line.index(value)}})
            self.assertEqual(signature["activeParameter"], parameter)

    def test_completion_offers_unused_named_parameters_in_unfinished_calls(self):
        path = ROOT / "editor-complete-named.y"
        uri = path.as_uri()
        declarations = (
            'int compute(int width,int height=3,int color=0){return width+height+color;}\n'
            'int convert<T,U>(T number,U scale){return number;}\n'
            'class Painter { int draw(int width,int height=3){return width+height;} };\n'
            'Painter painter;\n'
            'int choose(int width,int color=0){return width+color;}\n'
            'real choose(real length,real ratio=1.0){return length*ratio;}\n'
            'auto alias=&compute;\n'
        )
        server = LanguageServer(Mock())
        self.addCleanup(server.close)

        def complete(fragment):
            before, _, after = fragment.partition("@")
            server.documents[uri] = Document(path, declarations + before + after, version=1)
            result = server.completion({"textDocument": {"uri": uri},
                                        "position": {"line": 7, "character": len(before.encode("utf-16-le")) // 2}})
            return {item["label"]: item for item in result["items"] if "filterText" in item}

        matches = complete('out(u8"🍎");outnum(compute(4, color=9, he@')
        self.assertEqual(list(matches), ["height="])
        self.assertEqual(matches["height="]["textEdit"]["newText"], "height=")
        self.assertEqual(matches["height="]["textEdit"]["range"]["start"]["character"],
                         len('out(u8"🍎");outnum(compute(4, color=9, '.encode("utf-16-le")) // 2)
        self.assertEqual(list(complete("outnum(compute(convert<int,real>(4,1.0), co@")), ["color="])
        self.assertEqual(list(complete("outnum(painter.draw(width=4, he@")), ["height="])
        self.assertEqual(list(complete("outnum(choose(width=4, @")), ["color="])
        self.assertEqual(complete("outnum(alias(4, co@"), {})
        self.assertEqual(complete('outnum(compute("co@'), {})
        self.assertEqual(complete("outnum(compute(width=4, he@ight=3));")["height="]["textEdit"]["newText"], "height")

    def test_completion_specializes_nested_generic_member_results(self):
        path = ROOT / "editor-generic-chain.y"
        uri = path.as_uri()
        source = (
            'import std.option as o;\nimport std.result as r;\n'
            'class Reading { int value; void init(int number){value=number;} int get() const {return value;} };\n'
            'auto outer=r::ok(o::some(Reading(7)));\n'
            'outnum(outer.value().value().get());\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        params = {"textDocument": {"uri": uri},
                  "position": {"line": 4, "character": len("outnum(outer.value().value().")}}
        self.assertIn("get", [item["label"] for item in server.completion(params)["items"]])
        definition = server.definition(params)
        self.assertEqual((definition["uri"], definition["range"]["start"]["line"]), (uri, 2))

    def test_range_loop_bindings_show_inferred_types_only_in_their_body(self):
        path = ROOT / "editor-loop-locals.y"
        uri = path.as_uri()
        source = (
            'import std.iter as iter;\n'
            'real samples[2][2]=[[1.0,2.0],[3.0,4.0]];\n'
            'for(auto index,\n'
            '    ref row\n'
            '    in samples){\n'
            '    outnum(index);outnum(len(row));\n'
            '}\n'
            'for(auto point in u8"中🍎"){out(point);}\n'
            'for(auto step in iter::range(3)){outnum(step);}\n'
            'out("done");\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        hints = {(item["position"]["line"], item["position"]["character"]): item["label"]
                 for item in document.inlays}
        for line, name, kind in ((2, "index", "int"), (3, "row", "real[2]"),
                                 (7, "point", "int"), (8, "step", "int")):
            end = source.splitlines()[line].index(name) + len(name)
            self.assertEqual(hints[line, end], ": " + kind)
        offset = source.index("len(row)") + len("len(")
        names, _ = server.candidates(document, offset)
        self.assertEqual(names["row"].value_type, "real[2]")
        names, _ = server.candidates(document, source.index('out("done")'))
        self.assertNotIn("row", names)

    def test_destructuring_types_and_definitions_follow_the_binding_scope(self):
        path = ROOT / "editor-unpacked-locals.y"
        uri = path.as_uri()
        source = (
            'auto [outside,_]=[1,2];\n'
            'real rows[2][2]=[[1.0,2.0],[3.0,4.0]];\n'
            'for(auto [first,\n'
            '          /* 梨🍐 */ second] in rows){\n'
            '    outnum(first+second+outside);\n'
            '}\n'
            'outnum(outside);\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        hints = {(item["position"]["line"], item["position"]["character"]): item["label"]
                 for item in document.inlays}
        for line, name, kind in ((0, "outside", "int"), (2, "first", "real"), (3, "second", "real")):
            text = source.splitlines()[line]
            prefix = text[:text.index(name) + len(name)]
            units = len(prefix.encode("utf-16-le")) // 2
            self.assertEqual(hints[line, units], ": " + kind)
        names, _ = server.candidates(document, source.index("first+second"))
        self.assertEqual(names["first"].value_type, "real")
        self.assertEqual(names["second"].value_type, "real")
        point = {"textDocument": {"uri": uri}, "position": {"line": 4, "character": 18}}
        self.assertEqual(server.definition(point)["range"]["start"]["line"], 3)
        names, _ = server.candidates(document, source.index("outnum(outside)"))
        self.assertNotIn("first", names)
        self.assertNotIn("second", names)
        self.assertIn("outside", names)

    def test_comprehension_bindings_cover_the_projection_and_filter_but_not_the_source(self):
        path = ROOT / "editor-comprehension-locals.y"
        uri = path.as_uri()
        source = (
            'result::Status main(){\n'
            '    real score[2][2]=[[1.0,2.0],[3.0,4.0]];\n'
            '    auto projected=[score for [level, /* 梨🍐 */ score] in score if level>1.0];\n'
            '    auto kept=[entry for entry in projected if entry>0.0];\n'
            '    return result::success();\n'
            '}\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])

        def definition(line, prefix):
            complete = source.splitlines()[line]
            position = complete.index(prefix) + len(prefix)
            units = len(complete[:position].encode("utf-16-le")) // 2
            return server.definition({"textDocument": {"uri": uri},
                                      "position": {"line": line, "character": units}})["range"]["start"]

        self.assertEqual(definition(2, "[sco")["line"], 2)
        self.assertEqual(definition(2, "in sco")["line"], 1)
        self.assertEqual(definition(2, "if lev")["line"], 2)
        self.assertEqual(definition(3, "[ent")["line"], 3)
        self.assertEqual(definition(3, "if ent")["line"], 3)
        names, _ = server.candidates(document, source.index("    return"))
        self.assertNotIn("level", names)
        self.assertNotIn("entry", names)
        self.assertEqual(names["score"].value_type, "real")

    def test_free_function_calls_navigate_to_the_selected_ordinary_or_generic_overload(self):
        path = ROOT / "editor-function-fallback.y"
        uri = path.as_uri()
        source = (
            'int adjust(int value){return value+10;}\n'
            'int adjust(bool value){return 20;}\n'
            'auto adjust(auto value){return value;}\n'
            'int main(){\n'
            '    println(adjust(2));\n'
            '    println(adjust(true));\n'
            '    println(adjust(1.5));\n'
            '    println(adjust<real>(2.75));\n'
            '    return 0;\n'
            '}\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])
        for line, expected in ((4, 0), (5, 1), (6, 2), (7, 2)):
            params = {"textDocument": {"uri": uri}, "position": {"line": line, "character": 14}}
            with self.subTest(line=line):
                definition = server.definition(params)
                self.assertEqual(definition["range"]["start"]["line"], expected)

    def test_optional_bindings_keep_distinct_success_and_failure_scopes(self):
        path = ROOT / "editor-optional-locals.y"
        uri = path.as_uri()
        source = (
            'int main(){\n'
            '    int value=9;\n'
            '    if let value=option::some(value){\n'
            '        println(value);\n'
            '    } else {\n'
            '        println(value);\n'
            '    }\n'
            '    guard let count=option::some(4) else {\n'
            '        println(value);\n'
            '        return 0;\n'
            '    }\n'
            '    return count;\n'
            '}\n'
        )
        document = Document(path, source, version=1)
        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = document
        server.report(uri, document, document.revision, {path: source})
        self.assertEqual(server.transport.send.call_args.args[0]["params"]["diagnostics"], [])

        def definition(line, prefix):
            column = source.splitlines()[line].index(prefix) + len(prefix)
            params = {"textDocument": {"uri": uri}, "position": {"line": line, "character": column}}
            return server.definition(params)["range"]["start"]["line"]

        self.assertEqual(definition(2, "some(val"), 1)
        self.assertEqual(definition(3, "println(val"), 2)
        self.assertEqual(definition(5, "println(val"), 1)
        self.assertEqual(definition(11, "return cou"), 7)
        names, _ = server.candidates(document, source.index("        return 0;"))
        self.assertNotIn("count", names)

    def test_utf16_offsets_follow_the_working_text_of_each_edit(self):
        path = ROOT / "editor-positions.y"
        uri = path.as_uri()
        text = "😀x\r\nbefore\r20\u2028x\n"
        original = Document(path, text, version=1)
        self.assertEqual(original.line_starts, (0, 4, 11, 16))
        self.assertEqual(original.offset({"line": 0, "character": 1}), 0)
        self.assertEqual(original.offset({"line": 0, "character": 2}), 1)
        self.assertEqual(original.offset({"line": 0, "character": 20}), 2)
        self.assertEqual(original.line(2), "20\u2028x")

        server = LanguageServer(Mock())
        self.addCleanup(server.close)
        server.documents[uri] = original
        server.changed({
            "textDocument": {"uri": uri, "version": 2},
            "contentChanges": [
                {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 2}},
                 "rangeLength": 2, "text": "a\n"},
                {"range": {"start": {"line": 2, "character": 0}, "end": {"line": 2, "character": 6}},
                 "rangeLength": 6, "text": "工作"},
            ],
        })
        updated = server.documents[uri]
        self.assertEqual(updated.text, "a\nx\r\n工作\r20\u2028x\n")
        self.assertEqual(updated.line(2), "工作")
        self.assertEqual(updated.offset({"line": 3, "character": 0}), 8)
        self.assertEqual(original.line(1), "before")

    def test_live_completion_definition_and_diagnostics_use_project_includes(self):
        with work_directory("yc editor ") as directory:
            project = Path(directory).resolve()
            (project / "parts").mkdir()
            included = project / "parts" / "values.y"
            library = (
                "namespace values {\nint distance(int number){return number*2;}\n"
                "class Meter { private int secret; real reading; void reset(){reading=0;this.secret=0;} };\n"
                "class Holder { Meter meters[2]; auto select(){return meters[0];} };\n}\n"
            )
            included.write_text(library, encoding="utf-8")
            standalone = project / "parts" / "model.y"
            standalone.write_text("int offlineModel(){return 2;}", encoding="utf-8")
            other = project / "parts" / "other.y"
            other.write_text('#include "values.y"\noutnum(values::distance(8));\n'
                             'namespace unrelated {int distance(int n){return n;}}\n'
                             'outnum(unrelated::distance(2)); // distance\n', encoding="utf-8")
            manifest = project / "yproject.toml"
            manifest_text = ('[project]\nsource="main.y"\nstrict_includes=true\n'
                             '[profiles.editor.project]\ninclude_dirs=["parts"]\n')
            manifest.write_text(manifest_text, encoding="utf-8")
            uri = (project / "main.y").as_uri()
            valid = '#include "values.y"\nvalues::Meter meter;values::Holder holder;\noutnum(values::distance(2));'
            prefix = 'int text[4]="😀";holder.meters[0].re'
            draft = valid + "\n" + prefix
            position = {"line": 3, "character": len(prefix.encode("utf-16-le")) // 2}
            process = subprocess.Popen([sys.executable, str(ROOT / "main.py"), "lsp"], cwd=project,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            transport = MessageStream(process.stdout, process.stdin)
            incoming = Queue()

            def receive():
                for message in iter(transport.read, None):
                    incoming.put(message)

            thread = Thread(target=receive, daemon=True)
            thread.start()

            def send(method, params=None, *, request=None):
                message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
                if request is not None:
                    message["id"] = request
                transport.send(message)

            def response(request):
                while (message := incoming.get(timeout=10)).get("id") != request:
                    pass
                self.assertNotIn("error", message, message)
                return message["result"]

            def error_response(request):
                while (message := incoming.get(timeout=10)).get("id") != request:
                    pass
                return message["error"]["message"]

            def diagnostics(version):
                while True:
                    message = incoming.get(timeout=10)
                    params = message.get("params", {})
                    if params.get("uri") == uri and params.get("version") == version:
                        return params["diagnostics"]

            def change(version, text):
                send("textDocument/didChange",
                     {"textDocument": {"uri": uri, "version": version}, "contentChanges": [{"text": text}]})

            try:
                send("initialize", {"rootUri": project.as_uri(), "initializationOptions": {
                    "buildProfile": "editor", "projectUri": project.as_uri(),
                }, "capabilities": {"textDocument": {
                    "documentSymbol": {"hierarchicalDocumentSymbolSupport": True},
                }}}, request=1)
                capabilities = response(1)["capabilities"]
                self.assertEqual(capabilities["positionEncoding"], "utf-16")
                self.assertEqual(capabilities["textDocumentSync"], 2)
                self.assertTrue(capabilities["documentSymbolProvider"])
                self.assertTrue(capabilities["workspaceSymbolProvider"])
                self.assertTrue(capabilities["referencesProvider"])
                self.assertTrue(capabilities["renameProvider"]["prepareProvider"])
                self.assertEqual(capabilities["codeActionProvider"]["codeActionKinds"], ["quickfix"])
                self.assertTrue(capabilities["inlayHintProvider"])
                send("textDocument/didOpen", {"textDocument": {"uri": uri, "text": draft, "version": 1}})
                self.assertEqual(diagnostics(1)[0]["message"], "invalid syntax")
                send("textDocument/completion", {"textDocument": {"uri": uri}, "position": position}, request=2)
                completions = response(2)["items"]
                self.assertEqual([item["label"] for item in completions], ["reading", "reset"])
                self.assertEqual(completions[0]["textEdit"]["range"]["start"]["character"], position["character"] - 2)
                alternate = valid + "\noutnum(holder.select().reading);"
                change(2, alternate)
                self.assertEqual(diagnostics(2), [])
                send("textDocument/completion", {"textDocument": {"uri": uri}, "position": {
                    "line": 3, "character": alternate.splitlines()[3].index(".reading") + 3,
                }}, request=11)
                self.assertEqual([item["label"] for item in response(11)["items"]], ["reading", "reset"])
                namespaced = (valid + "\nnamespace different {class Meter { int wrong; };}\n"
                              "namespace values {Meter create(){return Meter();}}\n"
                              "outnum(values::create()\n    .reading);")
                change(12, namespaced)
                self.assertEqual(diagnostics(12), [])
                send("textDocument/completion", {"textDocument": {"uri": uri}, "position": {
                    "line": 6, "character": len("    .re"),
                }}, request=31)
                self.assertEqual([item["label"] for item in response(31)["items"]], ["reading", "reset"])
                inferred_receiver = namespaced + "\nauto made(){return values::create();}\n"
                change(13, inferred_receiver)
                self.assertEqual(diagnostics(13), [])
                change(14, inferred_receiver + "outnum(made()\n    .re")
                self.assertEqual(diagnostics(14)[0]["message"], "invalid syntax")
                send("textDocument/completion", {"textDocument": {"uri": uri}, "position": {
                    "line": 9, "character": len("    .re"),
                }}, request=32)
                self.assertEqual([item["label"] for item in response(32)["items"]], ["reading", "reset"])
                change(3, valid)
                self.assertEqual(diagnostics(3), [])
                send("textDocument/definition",
                     {"textDocument": {"uri": uri}, "position": {"line": 2, "character": 17}}, request=3)
                definition = response(3)
                self.assertEqual(definition["uri"], included.as_uri())
                self.assertEqual(definition["range"]["start"]["line"], 1)
                requested = {"textDocument": {"uri": uri}, "position": {"line": 2, "character": 17}}
                send("textDocument/references", requested | {"context": {"includeDeclaration": True}}, request=17)
                references = {(item["uri"], item["range"]["start"]["line"]) for item in response(17)}
                self.assertEqual(references, {(included.as_uri(), 1), (uri, 2), (other.as_uri(), 1)})
                send("textDocument/didOpen", {"textDocument": {"uri": included.as_uri(),
                     "text": "\n" + library, "version": 1}})
                self.assertEqual(diagnostics(3), [])
                send("textDocument/references", requested | {"context": {"includeDeclaration": True}}, request=29)
                references = {(item["uri"], item["range"]["start"]["line"]) for item in response(29)}
                self.assertEqual(references, {(included.as_uri(), 2), (uri, 2), (other.as_uri(), 1)})
                send("textDocument/didClose", {"textDocument": {"uri": included.as_uri()}})
                self.assertEqual(diagnostics(3), [])
                included.write_text("\n\n" + library, encoding="utf-8")
                library_update = {"changes": [{"uri": included.as_uri(), "type": 2}]}
                send("workspace/didChangeWatchedFiles", library_update)
                self.assertEqual(diagnostics(3), [])
                send("textDocument/references", requested | {"context": {"includeDeclaration": True}}, request=30)
                references = {(item["uri"], item["range"]["start"]["line"]) for item in response(30)}
                self.assertEqual(references, {(included.as_uri(), 3), (uri, 2), (other.as_uri(), 1)})
                included.write_text(library, encoding="utf-8")
                send("workspace/didChangeWatchedFiles", library_update)
                self.assertEqual(diagnostics(3), [])
                send("textDocument/documentHighlight", requested, request=18)
                highlight, = response(18)
                self.assertEqual(highlight["range"]["start"], {"line": 2, "character": 15})
                send("textDocument/signatureHelp", {"textDocument": {"uri": uri},
                     "position": {"line": 2, "character": valid.splitlines()[2].index("(2") + 2}}, request=4)
                signature = response(4)
                self.assertIn("distance", signature["signatures"][0]["label"])
                self.assertIn("number", signature["signatures"][0]["parameters"][0]["label"])
                send("textDocument/documentSymbol", {"textDocument": {"uri": uri}}, request=6)
                self.assertEqual([item["name"] for item in response(6)], ["meter", "holder"])
                send("textDocument/documentSymbol", {"textDocument": {"uri": included.as_uri()}}, request=7)
                namespace, = response(7)
                self.assertEqual(namespace["name"], "values")
                distance, meter, holder = namespace["children"]
                self.assertEqual(distance["selectionRange"]["start"], {"line": 1, "character": 4})
                self.assertEqual([item["name"] for item in meter["children"]], ["secret", "reading", "reset"])
                self.assertEqual([item["name"] for item in holder["children"]], ["meters", "select"])
                self.assertEqual(namespace["range"]["end"], {"line": 4, "character": 1})
                send("textDocument/completion", {"textDocument": {"uri": included.as_uri()}, "position": {
                    "line": 2, "character": library.splitlines()[2].index(".secret") + 3,
                }}, request=12)
                self.assertEqual([item["label"] for item in response(12)["items"]], ["secret"])
                send("textDocument/formatting", {"textDocument": {"uri": included.as_uri()},
                     "options": {"tabSize": 2, "insertSpaces": True}}, request=10)
                formatting, = response(10)
                self.assertIn("\n  int distance", formatting["newText"])
                self.assertIn("\n  class Meter", formatting["newText"])
                self.assertEqual(formatting["range"]["end"], {"line": 5, "character": 0})
                send("workspace/symbol", {"query": "offLineModel"}, request=8)
                self.assertEqual([item["location"]["uri"] for item in response(8)], [standalone.as_uri()])
                callable_source = (valid + "\nvoid display(){auto calculate=&values::distance;outnum(calculate(2));}"
                                   "\nT identity<T>(T value){return value;}"
                                   "\nauto apply=&identity<real>;outnum(apply(1.5));"
                                   "\nvoid scopes(){int count=1;if(1){int count=2;outnum(count);}outnum(count);}"
                                   " // count remains in the comment"
                                   '\nint text[2]="😀";auto samples=[[1,2.5],[3,4]];'
                                   'auto part=slice(samples[0],0,1);auto meterCopy=values::Meter();auto active=true;'
                                   '\nauto makeMeter(){values::Meter value;return value;}'
                                   '\nvoid inferMember(){auto local=makeMeter();outnum(local.reading);}'
                                   '\nint offset(int number){return number+4;}'
                                   '\nvoid chooseCall(){int flag=1;auto chosen=(flag!=0)?&values::distance:&offset;'
                                   'outnum(chosen(5));}'
                                   '\nauto makeCallable(){return &offset;}'
                                   '\nvoid callReturned(){auto fn=makeCallable();outnum(fn(2));}'
                                   '\nint label[2]="😀";outnum(values::distance(4)); // distance')
                callable_line = callable_source.splitlines()[3]
                change(5, callable_source)
                self.assertEqual(diagnostics(5), [])
                send("textDocument/signatureHelp", {"textDocument": {"uri": uri}, "position": {
                    "line": 3, "character": callable_line.index("calculate(") + len("calculate("),
                }}, request=13)
                callable_signature, = response(13)["signatures"]
                self.assertEqual(callable_signature, {
                    "label": "int calculate(int number)", "parameters": [{"label": "int number"}],
                })
                send("textDocument/hover", {"textDocument": {"uri": uri}, "position": {
                    "line": 3, "character": callable_line.index("calculate(") + 2,
                }}, request=14)
                self.assertEqual(response(14)["contents"]["value"], "int calculate(int number)")
                send("textDocument/definition", {"textDocument": {"uri": uri}, "position": {
                    "line": 3, "character": callable_line.index("calculate(") + 2,
                }}, request=15)
                self.assertEqual(response(15)["range"]["start"], {"line": 3, "character": callable_line.index("calculate=")})
                send("textDocument/signatureHelp", {"textDocument": {"uri": uri}, "position": {
                    "line": 5, "character": callable_source.splitlines()[5].index("apply(") + len("apply("),
                }}, request=16)
                self.assertEqual(response(16)["signatures"], [{
                    "label": "real apply(real value)", "parameters": [{"label": "real value"}],
                }])
                scopes_line = callable_source.splitlines()[6].partition("//")[0]
                send("textDocument/documentHighlight", {"textDocument": {"uri": uri}, "position": {
                    "line": 6, "character": scopes_line.rindex("count") + 1,
                }}, request=19)
                self.assertEqual([highlight["range"]["start"]["character"] for highlight in response(19)],
                                 [scopes_line.index("count"), scopes_line.rindex("count")])
                rename_at = {"textDocument": {"uri": uri}, "position": {
                    "line": 6, "character": scopes_line.index("count"),
                }}
                send("textDocument/prepareRename", rename_at, request=20)
                self.assertEqual(response(20), {"range": {
                    "start": rename_at["position"], "end": {"line": 6, "character": scopes_line.index("count") + 5},
                }, "placeholder": "count"})
                send("textDocument/rename", rename_at | {"newName": "total"}, request=21)
                edits = response(21)["changes"][uri]
                self.assertEqual([edit["range"]["start"]["character"] for edit in edits],
                                 [scopes_line.index("count"), scopes_line.rindex("count")])
                self.assertEqual([edit["newText"] for edit in edits], ["total", "total"])
                send("textDocument/rename", rename_at | {"newName": "if"}, request=22)
                self.assertIn("not a valid Y identifier", error_response(22))
                send("textDocument/prepareRename", requested, request=23)
                self.assertEqual(response(23), {"range": {
                    "start": {"line": 2, "character": 15}, "end": {"line": 2, "character": 23},
                }, "placeholder": "distance"})
                send("textDocument/rename", requested | {"newName": "lengthOf"}, request=38)
                changes = response(38)["changes"]
                self.assertEqual(set(changes), {uri, included.as_uri(), other.as_uri()})
                self.assertEqual([edit["range"]["start"]["line"] for edit in changes[included.as_uri()]], [1])
                self.assertEqual([edit["range"]["start"]["line"] for edit in changes[other.as_uri()]], [1])
                original_source = callable_source.splitlines()
                last_line = original_source[-1]
                col = len(last_line[:last_line.index("distance")].encode("utf-16-le")) // 2
                self.assertEqual(changes[uri][-1]["range"]["start"], {"line": len(original_source) - 1, "character": col})
                self.assertEqual(len(changes[uri]), 4)
                self.assertTrue(all(edit["newText"] == "lengthOf" for edits in changes.values() for edit in edits))
                send("textDocument/rename", requested | {"newName": "Meter"}, request=39)
                self.assertIn("renaming would change", error_response(39))
                parameter_line = callable_source.splitlines()[4]
                parameter = {"textDocument": {"uri": uri}, "position": {
                    "line": 4, "character": parameter_line.rindex("value") + 2,
                }}
                send("textDocument/rename", parameter | {"newName": "input"}, request=24)
                edits = response(24)["changes"][uri]
                self.assertEqual([edit["range"]["start"]["character"] for edit in edits],
                                 [parameter_line.index("value"), parameter_line.rindex("value")])
                hint_request = {"textDocument": {"uri": uri}, "range": {
                    "start": {"line": 3, "character": 0}, "end": {"line": 8, "character": 0},
                }}
                send("textDocument/inlayHint", hint_request, request=25)
                inlays = response(25)
                self.assertEqual([(hint["position"]["line"], hint["label"], hint["kind"]) for hint in inlays], [
                    (3, ": fn(int) -> int", 1), (5, ": fn(real) -> real", 1), (7, ": real[2][2]", 1),
                    (7, ": real[]", 1), (7, ": values::Meter", 1), (7, ": bool", 1),
                ])
                examples = callable_source.splitlines()[7]
                self.assertEqual(inlays[2]["position"]["character"], examples.index("samples=") + len("samples") + 1)
                local_line = callable_source.splitlines()[9]
                send("textDocument/completion", {"textDocument": {"uri": uri}, "position": {
                    "line": 9, "character": local_line.index(".reading") + 2,
                }}, request=27)
                self.assertEqual([item["label"] for item in response(27)["items"]], ["reading", "reset"])
                send("textDocument/hover", {"textDocument": {"uri": uri}, "position": {
                    "line": 9, "character": local_line.rindex("local") + 2,
                }}, request=28)
                self.assertEqual(response(28)["contents"]["value"], "values::Meter local")
                choice_line = callable_source.splitlines()[11]
                send("textDocument/signatureHelp", {"textDocument": {"uri": uri}, "position": {
                    "line": 11, "character": choice_line.index("chosen(") + len("chosen("),
                }}, request=31)
                signature, = response(31)["signatures"]
                self.assertEqual(signature, {"label": "int chosen(int)", "parameters": [{"label": "int"}]})
                returned_line = callable_source.splitlines()[13]
                send("textDocument/signatureHelp", {"textDocument": {"uri": uri}, "position": {
                    "line": 13, "character": returned_line.index("fn(") + len("fn("),
                }}, request=32)
                signature, = response(32)["signatures"]
                self.assertEqual(signature, {"label": "int fn(int)", "parameters": [{"label": "int"}]})
                change(6, valid)
                self.assertEqual(diagnostics(6), [])
                send("textDocument/inlayHint", hint_request, request=26)
                self.assertEqual(response(26), [])
                send("textDocument/didOpen", {"textDocument": {"uri": included.as_uri(),
                     "text": library.replace("distance", "scaled"), "version": 1}})
                self.assertIn("distance", diagnostics(6)[0]["message"])
                change(7, valid.replace("distance", "scaled"))
                self.assertEqual(diagnostics(7), [])
                send("workspace/symbol", {"query": "values::scaled"}, request=9)
                self.assertEqual([item["location"]["uri"] for item in response(9)], [included.as_uri()])
                self.assertEqual(included.read_text(encoding="utf-8"), library)
                manifest.write_text(manifest_text.replace("profiles.editor", "profiles.release"), encoding="utf-8")
                update = {"changes": [{"uri": manifest.as_uri(), "type": 2}]}
                send("workspace/didChangeWatchedFiles", update)
                self.assertIn("unknown build profile 'editor'", diagnostics(7)[0]["message"])
                manifest.write_text(manifest_text, encoding="utf-8")
                send("workspace/didChangeWatchedFiles", update)
                self.assertEqual(diagnostics(7), [])

                prefix = "/*😀*/ outnum(values::"
                change(8, '#include "values.y"\r\n' + prefix + "missing(2));\r\noutnum(unknown);\r\n")
                self.assertTrue(diagnostics(8))
                start = len(prefix.encode("utf-16-le")) // 2
                send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 9}, "contentChanges": [
                    {"range": {"start": {"line": 1, "character": start},
                               "end": {"line": 1, "character": start + 7}}, "rangeLength": 7, "text": "scaled"},
                    {"range": {"start": {"line": 2, "character": 0},
                               "end": {"line": 3, "character": 0}}, "text": ""},
                ]})
                self.assertEqual(diagnostics(9), [])
                send("textDocument/definition", {"textDocument": {"uri": uri},
                     "position": {"line": 1, "character": start + 1}}, request=39)
                self.assertEqual(response(39)["uri"], included.as_uri())

                unicode_include = included.with_name("例😀.y")
                unicode_include.write_text("int inspect(){return 3;}", encoding="utf-8")
                native_include = included.with_name("native.hpp")
                native_include.write_text("inline int native_value(){return 5;}", encoding="utf-8")
                include_draft = project / "include-draft.y"
                lines = ['  #include "va"', '#include <ter', '#include "parts/例😀.y"',
                         '#include cpp "parts/na"', '/*', '#include "va"', '*/']
                include_draft.write_text("\n".join(lines), encoding="utf-8")
                document = {"uri": include_draft.as_uri()}
                send("textDocument/completion", {"textDocument": document, "position": {
                    "line": 0, "character": lines[0].rindex('"'),
                }}, request=33)
                suggested, = response(33)["items"]
                self.assertEqual(suggested["label"], "values.y")
                self.assertEqual(suggested["textEdit"]["newText"], "values.y")
                send("textDocument/completion", {"textDocument": document, "position": {
                    "line": 1, "character": len(lines[1]),
                }}, request=34)
                suggested = next(item for item in response(34)["items"] if item["label"] == "terminal.y")
                self.assertEqual(suggested["textEdit"]["newText"], "terminal.y>")
                send("textDocument/definition", {"textDocument": document, "position": {
                    "line": 2, "character": len(lines[2][:lines[2].rindex('"')].encode("utf-16-le")) // 2,
                }}, request=35)
                self.assertEqual(response(35)["uri"], unicode_include.as_uri())
                send("textDocument/completion", {"textDocument": document, "position": {
                    "line": 3, "character": lines[3].rindex('"'),
                }}, request=36)
                suggested, = response(36)["items"]
                self.assertEqual((suggested["label"], suggested["textEdit"]["newText"]), ("native.hpp", "parts/native.hpp"))
                send("textDocument/completion", {"textDocument": document, "position": {
                    "line": 5, "character": lines[5].rindex('"'),
                }}, request=37)
                self.assertNotIn("values.y", [item["label"] for item in response(37)["items"]])
                side_effect = included.with_name("run_inspect.y")
                side_effect.write_text("int inspect(){return 99;}outnum(inspect());", encoding="utf-8")
                missing = "// before the imports 😀\r\n#define ENTRY 2\r\noutnum(inspect());\r\n"
                change(8, missing)
                issue, = diagnostics(8)
                self.assertIn("inspect", issue["message"])
                send("textDocument/codeAction", {"textDocument": {"uri": uri}, "range": issue["range"],
                     "context": {"diagnostics": [issue], "only": ["quickfix"]}}, request=40)
                fix, = response(40)
                self.assertTrue(fix["isPreferred"])
                self.assertEqual(fix["title"], 'Add #include "parts/例😀.y"')
                edit, = fix["edit"]["changes"][uri]
                self.assertEqual(edit["range"]["start"], {"line": 2, "character": 0})
                self.assertEqual(edit["newText"], '#include "parts/例😀.y"\r\n')
                change(9, missing.replace("outnum", edit["newText"] + "outnum"))
                self.assertEqual(diagnostics(9), [])
                send("shutdown", request=5)
                self.assertIsNone(response(5))
                send("exit")
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                thread.join(timeout=5)
                process.stdin.close()
                process.stdout.close()
                error = process.stderr.read()
                process.stderr.close()
                self.assertEqual(error, b"")

    def test_debug_adapter_breaks_in_source_and_inspects_vm_frames(self):
        with work_directory("yc debug adapter ") as directory:
            folder = Path(directory)
            code = folder / "main.y"
            text = (
                "int twice(int value){\n"
                "    int result=value*2;bool ready=true;\n"
                "    return result;\n"
                "}\n"
                "class Sample{real readings[2][2];};Sample data[2];data[1].readings[0][1]=2.5;\n"
                "int dispatch(int value,const ref Sample snapshot){int base=value+4;auto callback=&twice;"
                "return callback(value);}\n"
                "int first=twice(1);int skipped=twice(2);int answer=dispatch(3,data[1]);\n"
                "outnum(answer);\n"
                '#include <thread.y>\n'
                "int task(int input){\n"
                "    int local=input*10;\n"
                "    local+=1;\n"
                "    return local;\n"
                "}\n"
                "int a=thread_start(&task,4);int b=thread_start(&task,6);int results[1];\n"
                "thread_join(a,results);outnum(results[0]);thread_join(b,results);outnum(results[0]);\n"
                "int worker_fault(int invalid){return 10/invalid;}\n"
                "int failing=thread_start(&worker_fault,0);outnum(thread_join(failing,results));\n"
                "int divisor=0;outnum(10/divisor);\n"
            )
            code.write_text(text, encoding="utf-8")
            process = subprocess.Popen([sys.executable, str(ROOT / "main.py"), "debug-adapter"], cwd=folder,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            transport = MessageStream(process.stdout, process.stdin)
            incoming = Queue()
            pending = []

            def receive():
                for message in iter(transport.read, None):
                    incoming.put(message)

            thread = Thread(target=receive, daemon=True)
            thread.start()

            def wait_for(key, value):
                for index, message in enumerate(pending):
                    if message.get(key) == value:
                        return pending.pop(index)
                while (message := incoming.get(timeout=10)).get(key) != value:
                    pending.append(message)
                return message

            def send(seq, command, **arguments):
                transport.send({"seq": seq, "type": "request", "command": command, "arguments": arguments})

            def reply(seq):
                result = wait_for("request_seq", seq)
                self.assertTrue(result["success"], result)
                return result.get("body", {})

            try:
                send(1, "initialize")
                capabilities = reply(1)
                self.assertTrue(capabilities["supportsConfigurationDoneRequest"])
                self.assertTrue(capabilities["supportsFunctionBreakpoints"])
                self.assertTrue(capabilities["supportsLogPoints"])
                self.assertTrue(capabilities["supportsSingleThreadExecutionRequests"])
                self.assertTrue(capabilities["supportsDataBreakpoints"])
                self.assertTrue(capabilities["supportsSetVariable"])
                self.assertTrue(capabilities["supportsSetExpression"])
                self.assertTrue(capabilities["supportsLoadedSourcesRequest"])
                self.assertTrue(capabilities["supportsBreakpointLocationsRequest"])
                send(2, "launch", program="main.y", cwd=str(folder))
                wait_for("event", "initialized")
                send(62, "loadedSources")
                sources = {source["name"]: Path(source["path"]) for source in reply(62)["sources"]}
                self.assertEqual(sources["main.y"], code)
                self.assertTrue(sources["thread.y"].is_file())
                send(63, "breakpointLocations", source={"path": str(code)}, line=2, endLine=4)
                self.assertEqual(reply(63)["breakpoints"], [{"line": 2}, {"line": 3}])
                send(3, "setBreakpoints", source={"path": str(code)},
                     breakpoints=[{"line": 3, "condition": "value * 2 >= 4 && value != 0", "hitCondition": "2"},
                                  {"line": 3, "condition": "value >= 2", "logMessage": "{{seen}} {value * 2 - 1}"},
                                  {"line": text.splitlines().index("    local+=1;") + 1}])
                source_stop, log_point, worker_stop = reply(3)["breakpoints"]
                self.assertTrue(source_stop["verified"] and log_point["verified"] and worker_stop["verified"])
                send(15, "setFunctionBreakpoints", breakpoints=[{"name": "twice", "condition": "value == 1"},
                                                                 {"name": "missing"}])
                function_stop, missing = reply(15)["breakpoints"]
                self.assertTrue(function_stop["verified"])
                self.assertFalse(missing["verified"])
                send(279, "y/runtimeTrace")
                self.assertFalse(reply(279)["enabled"])
                send(280, "y/runtimeTrace", enabled=True, external=True)
                self.assertTrue(reply(280)["enabled"])
                send(4, "configurationDone")
                reply(4)
                reply(2)
                event = wait_for("event", "stopped")["body"]
                self.assertEqual((event["reason"], event["hitBreakpointIds"]), ("breakpoint", [function_stop["id"]]))
                send(281, "y/runtimeTrace")
                early_trace = reply(281)
                self.assertTrue(any(item.get("function") == "twice" and item["kind"] == "call"
                                    for item in early_trace["events"]))
                self.assertEqual(early_trace["events"][-1]["kind"], "pause")
                send(73, "y/runtimeState", threadId=1)
                first_call = reply(73)["stackFrames"][0]
                send(16, "continue", threadId=1)
                reply(16)
                for value in (2, 3):
                    self.assertEqual(wait_for("event", "output")["body"],
                                     {"category": "console", "output": f"{{seen}} {value * 2 - 1}\n"})
                event = wait_for("event", "stopped")["body"]
                self.assertEqual((event["reason"], event["hitBreakpointIds"]), ("breakpoint", [source_stop["id"]]))
                send(5, "stackTrace", threadId=1)
                frames = reply(5)["stackFrames"]
                self.assertEqual((frames[0]["name"], frames[0]["line"]), ("twice", 3))
                self.assertEqual([frame["name"] for frame in frames], ["twice", "dispatch", "main"])
                send(70, "y/runtimeState", threadId=1)
                inspection = reply(70)
                self.assertEqual(inspection["threadId"], 1)
                self.assertEqual(inspection["totalFrames"], 3)
                self.assertTrue(inspection["threads"][0]["paused"])
                self.assertEqual([item["id"] for item in inspection["stackFrames"]], [item["id"] for item in frames])
                self.assertGreater(inspection["stackFrames"][0]["slot"], inspection["stackFrames"][1]["slot"])
                self.assertNotEqual(inspection["stackFrames"][0]["activation"], first_call["activation"])
                self.assertEqual(inspection["stackFrames"][1]["endSlot"], inspection["stackFrames"][0]["slot"] - 7)
                self.assertGreater(inspection["stackFrames"][0]["endSlot"], inspection["stackFrames"][0]["slot"])
                send(6, "scopes", frameId=frames[0]["id"])
                locals_scope = reply(6)["scopes"][0]
                locals_ = locals_scope["variablesReference"]
                send(7, "variables", variablesReference=locals_)
                variables = {item["name"]: item for item in reply(7)["variables"]}
                self.assertEqual(locals_scope["namedVariables"], len(variables))
                self.assertEqual((variables["value"]["value"], variables["result"]["value"]), ("3", "6"))
                self.assertEqual(variables["result"]["yMemory"]["length"], 1)
                self.assertGreaterEqual(variables["result"]["yMemory"]["slot"], inspection["stackFrames"][0]["slot"])
                send(8, "evaluate", expression="result", frameId=frames[0]["id"])
                self.assertEqual(reply(8)["result"], "6")
                send(17, "evaluate", expression="data[1]", frameId=frames[1]["id"])
                selected = reply(17)
                self.assertEqual((selected["result"], selected["namedVariables"]), ("Sample", 1))
                send(18, "variables", variablesReference=selected["variablesReference"], filter="named")
                readings, = reply(18)["variables"]
                self.assertEqual((readings["value"], readings["evaluateName"]), ("[2][2]", "data[1].readings"))
                self.assertEqual(readings["yMemory"]["length"], 4)
                send(276, "y/readVmSlots", variablesReference=selected["variablesReference"], name="readings", offset=1, count=2)
                raw = reply(276)
                self.assertEqual(raw["region"], readings["yMemory"])
                self.assertEqual([word["hex"] for word in raw["words"]], ["4004000000000000", "0000000000000000"])
                send(277, "y/readVmSlots", variablesReference=selected["variablesReference"], name="readings", offset=4)
                self.assertIn("outside the variable", wait_for("request_seq", 277)["message"])
                send(278, "y/readVmSlots", variablesReference=selected["variablesReference"], name="readings", count=65)
                self.assertIn("count of 1 to 64", wait_for("request_seq", 278)["message"])
                send(19, "evaluate", expression="data[1].readings[0]")
                row = reply(19)
                self.assertEqual((row["result"], row["indexedVariables"]), ("[2]", 2))
                send(20, "variables", variablesReference=row["variablesReference"], filter="indexed", start=1, count=1)
                entry, = reply(20)["variables"]
                self.assertEqual((entry["value"], entry["evaluateName"]), ("2.5", "data[1].readings[0][1]"))
                self.assertEqual(entry["yMemory"], {"slot": readings["yMemory"]["slot"] + 1, "length": 1})
                send(21, "evaluate", expression="data[1].readings[4]")
                self.assertIn("outside 0..1", wait_for("request_seq", 21)["message"])
                send(23, "evaluate", expression="result + data[1].readings[0][value - 2]")
                self.assertEqual(reply(23)["result"], "8.5")
                send(24, "evaluate", expression="base + value", frameId=frames[1]["id"])
                self.assertEqual(reply(24)["result"], "10")
                send(25, "evaluate", expression="(value > 0) || (10 / 0 > 0)")
                self.assertEqual(reply(25)["result"], "1")
                send(26, "evaluate", expression="twice(5)")
                self.assertIn("not a read-only debug expression", wait_for("request_seq", 26)["message"])
                send(46, "setVariable", variablesReference=locals_, name="result", value="2.5")
                self.assertFalse(wait_for("request_seq", 46)["success"])
                send(47, "setVariable", variablesReference=locals_, name="result", value="9223372036854775808")
                self.assertIn("signed 64-bit", wait_for("request_seq", 47)["message"])
                send(48, "evaluate", expression="result")
                self.assertEqual(reply(48)["result"], "6")
                send(49, "setVariable", variablesReference=locals_, name="result", value="0x9")
                self.assertEqual(reply(49), {"value": "9", "type": "int"})
                send(50, "setVariable", variablesReference=locals_, name="ready", value="3")
                self.assertFalse(wait_for("request_seq", 50)["success"])
                send(51, "setVariable", variablesReference=locals_, name="ready", value="false")
                self.assertEqual(reply(51), {"value": "false", "type": "bool"})
                send(52, "setVariable", variablesReference=row["variablesReference"], name="[1]", value="-0.0")
                self.assertEqual(reply(52), {"value": "-0.0", "type": "real"})
                send(53, "setExpression", expression="data[1].readings[0][1]", value="4.25", frameId=frames[1]["id"])
                self.assertEqual(reply(53), {"value": "4.25", "type": "real", "variablesReference": 0})
                send(54, "evaluate", expression="result + data[1].readings[0][1]")
                self.assertEqual(reply(54)["result"], "13.25")
                send(55, "evaluate", expression="snapshot.readings[0]", frameId=frames[1]["id"])
                locked = reply(55)
                send(56, "variables", variablesReference=locked["variablesReference"], start=1, count=1)
                entry, = reply(56)["variables"]
                self.assertEqual(entry["presentationHint"]["attributes"], ["readOnly"])
                send(57, "setVariable", variablesReference=locked["variablesReference"], name="[1]", value="5")
                self.assertIn("read-only", wait_for("request_seq", 57)["message"])
                send(64, "setExpression", expression="snapshot.readings[0][1]", value="5", frameId=frames[1]["id"])
                self.assertIn("read-only", wait_for("request_seq", 64)["message"])
                send(58, "scopes", frameId=frames[1]["id"])
                dispatch = reply(58)["scopes"][0]["variablesReference"]
                send(59, "setVariable", variablesReference=dispatch, name="callback", value="0")
                self.assertIn("read-only", wait_for("request_seq", 59)["message"])
                send(9, "stepOut", threadId=1)
                reply(9)
                self.assertEqual(wait_for("event", "stopped")["body"]["reason"], "step")
                send(27, "stepOut", threadId=1)
                reply(27)
                self.assertEqual(wait_for("event", "stopped")["body"]["reason"], "step")
                send(10, "stackTrace", threadId=1)
                self.assertEqual(reply(10)["stackFrames"][0]["name"], "main")
                send(22, "variables", variablesReference=row["variablesReference"])
                self.assertIn("unknown variable reference", wait_for("request_seq", 22)["message"])
                send(60, "setVariable", variablesReference=locals_, name="result", value="10")
                self.assertIn("unknown variable reference", wait_for("request_seq", 60)["message"])
                send(11, "continue", threadId=1)
                reply(11)
                self.assertEqual(wait_for("event", "output")["body"], {"category": "stdout", "output": "9"})
                stopped = []
                for _ in range(2):
                    worker = wait_for("event", "stopped")["body"]
                    self.assertEqual(worker["hitBreakpointIds"], [worker_stop["id"]])
                    self.assertFalse(worker["allThreadsStopped"])
                    stopped.append(worker["threadId"])
                self.assertEqual(len(set(stopped)), 2)
                self.assertEqual({wait_for("event", "thread")["body"]["threadId"] for _ in range(2)}, set(stopped))
                send(28, "threads")
                self.assertEqual({item["id"] for item in reply(28)["threads"]}, {1, *stopped})
                send(71, "y/runtimeState", threadId=1)
                inspection = reply(71)
                self.assertEqual(inspection["stackFrames"], [])
                self.assertEqual({item["id"] for item in inspection["threads"] if item["paused"]}, set(stopped))
                workers = {}
                for index, thread_id in enumerate(stopped):
                    seq = 29 + index * 3
                    send(seq, "stackTrace", threadId=thread_id)
                    frame, = reply(seq)["stackFrames"]
                    self.assertEqual(frame["name"], "task")
                    send(seq + 1, "scopes", frameId=frame["id"])
                    variables = reply(seq + 1)["scopes"][0]["variablesReference"]
                    send(seq + 2, "variables", variablesReference=variables)
                    value = next(item["value"] for item in reply(seq + 2)["variables"] if item["name"] == "local")
                    workers[value] = thread_id, variables
                self.assertEqual(set(workers), {"40", "60"})
                first, first_reference = workers["40"]
                second, second_reference = workers["60"]
                deadline = monotonic() + 2
                for request_id in range(76, 276):
                    send(request_id, "y/runtimeState", threadsOnly=True)
                    observed = reply(request_id)
                    main = next(item for item in observed["threads"] if item["id"] == 1)
                    if main.get("wait") or monotonic() >= deadline:
                        break
                    sleep(0.01)
                self.assertEqual(main.get("wait"), {"kind": "join", "handle": 1, "targetThreadId": first})
                send(72, "y/runtimeState", threadId=second)
                inspection = reply(72)
                self.assertEqual(inspection["threadId"], second)
                self.assertEqual([item["name"] for item in inspection["stackFrames"]], ["task"])
                send(74, "y/runtimeState", threadId=first)
                before_edit = reply(74)
                send(41, "dataBreakpointInfo", variablesReference=first_reference, name="local")
                selection = reply(41)
                self.assertEqual(selection["accessTypes"], ["write"])
                send(42, "setDataBreakpoints", breakpoints=[
                    {"dataId": selection["dataId"], "accessType": "write", "condition": "local >= 42",
                     "hitCondition": "1"},
                ])
                watch, = reply(42)["breakpoints"]
                self.assertTrue(watch["verified"])
                send(61, "setVariable", variablesReference=first_reference, name="local", value="42")
                self.assertEqual(reply(61)["value"], "42")
                send(35, "continue", threadId=first, singleThread=True)
                self.assertFalse(reply(35)["allThreadsContinued"])
                watched = wait_for("event", "stopped")["body"]
                self.assertEqual((watched["reason"], watched["threadId"], watched["hitBreakpointIds"]),
                                 ("data breakpoint", first, [watch["id"]]))
                send(75, "y/runtimeState", threadId=first)
                after_edit = reply(75)
                self.assertEqual(after_edit["stopId"], before_edit["stopId"] + 1)
                frame_before, frame_after = before_edit["stackFrames"][0], after_edit["stackFrames"][0]
                self.assertEqual(frame_before["activation"], frame_after["activation"])
                self.assertNotEqual(frame_before["id"], frame_after["id"])
                send(43, "evaluate", expression="local")
                self.assertEqual(reply(43)["result"], "43")
                send(36, "variables", variablesReference=first_reference)
                self.assertIn("unknown variable reference", wait_for("request_seq", 36)["message"])
                send(37, "variables", variablesReference=second_reference)
                self.assertIn("60", [item["value"] for item in reply(37)["variables"]])
                send(44, "setDataBreakpoints", breakpoints=[])
                self.assertEqual(reply(44)["breakpoints"], [])
                send(45, "continue", threadId=first, singleThread=True)
                self.assertFalse(reply(45)["allThreadsContinued"])
                self.assertEqual(wait_for("event", "thread")["body"], {"reason": "exited", "threadId": first})
                send(38, "continue", threadId=second)
                self.assertTrue(reply(38)["allThreadsContinued"])
                for value in ("43", "61"):
                    self.assertEqual(wait_for("event", "output")["body"], {"category": "stdout", "output": value})
                worker_failure = wait_for("event", "stopped")["body"]
                self.assertEqual(worker_failure["reason"], "exception")
                self.assertNotEqual(worker_failure["threadId"], 1)
                send(39, "exceptionInfo", threadId=worker_failure["threadId"])
                self.assertIn("division by zero", reply(39)["description"])
                send(40, "continue", threadId=worker_failure["threadId"])
                reply(40)
                worker_error = wait_for("event", "output")["body"]
                self.assertEqual(worker_error["category"], "stderr")
                self.assertIn("division by zero", worker_error["output"])
                self.assertEqual(wait_for("event", "output")["body"], {"category": "stdout", "output": "-2"})
                root_failure = wait_for("event", "stopped")["body"]
                self.assertEqual((root_failure["reason"], root_failure["threadId"]), ("exception", 1))
                send(12, "exceptionInfo", threadId=1)
                self.assertIn("division by zero", reply(12)["description"])
                send(13, "continue", threadId=1)
                reply(13)
                self.assertEqual(wait_for("event", "exited")["body"]["exitCode"], 1)
                final_trace = wait_for("event", "y/traceFinished")["body"]
                self.assertFalse(final_trace["enabled"])
                self.assertIn("threadStart", {item["kind"] for item in final_trace["events"]})
                self.assertIn("return", {item["kind"] for item in final_trace["events"]})
                host = [item for item in final_trace["events"] if item["kind"] == "hostCall" and item["detail"] == "thread_start"]
                self.assertTrue(host)
                self.assertTrue(all(item["durationUs"] >= 0 for item in host))
                main_joins = [item["kind"] for item in final_trace["events"]
                              if item["threadId"] == 1 and item.get("resource") == {"kind": "join", "handle": 1}]
                self.assertEqual(main_joins, ["waitStart", "waitEnd"])
                self.assertEqual(final_trace["events"][-1]["kind"], "threadExit")
                wait_for("event", "terminated")
                send(14, "disconnect")
                reply(14)
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                thread.join(timeout=5)
                process.stdin.close()
                process.stdout.close()
                error = process.stderr.read()
                process.stderr.close()
                self.assertEqual(error, b"")

    def test_vm_wait_snapshot_follows_mutex_owner_and_clears(self):
        services = ThreadServices(inspect=True)

        def call(operation, *args):
            memory = [0] * (MEMORY_SIZE + len(REGISTERS))
            memory[:len(args)] = args
            return services.invoke(operation, SimpleNamespace(memory=memory), "", ())

        lock = call(66)
        self.assertEqual(call(67, lock), 1)
        results = []

        def lock_and_release():
            results.append(call(88, lock, 4000))
            if results[-1] == 1:
                results.append(call(69, lock))

        worker = Thread(target=lock_and_release, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 2
            while worker not in (waits := services.debug_waits()) and monotonic() < deadline:
                sleep(0.01)
            self.assertEqual(waits.get(worker), ("mutex", lock, current_thread()))
        finally:
            call(69, lock)
            worker.join(timeout=5)
        self.assertEqual(results, [1, 0])
        self.assertEqual(services.debug_waits(), {})

    def test_runtime_trace_bounds_storage_and_preserves_the_final_batch(self):
        trace = RuntimeTrace(limit=3)
        trace.record("pause", 1, "Y VM")
        self.assertEqual(trace.snapshot()["total"], 0)
        started = trace.snapshot(enabled=True)
        for _ in range(5):
            trace.record("call", 1, "Y VM", function="f")
        live = trace.snapshot(after=3)
        self.assertEqual([item["id"] for item in live["events"]], [4, 5])
        archived = trace.snapshot(enabled=False)
        trace.record("return", 1, "Y VM")
        self.assertEqual(trace.snapshot(), archived)
        self.assertEqual(archived["discarded"], 2)
        self.assertEqual([item["id"] for item in archived["events"]], [3, 4, 5])
        microseconds = [item["us"] for item in archived["events"]]
        self.assertEqual(microseconds, sorted(microseconds))
        self.assertEqual([item["ms"] for item in archived["events"]], [value // 1000 for value in microseconds])
        restarted = trace.snapshot(enabled=True)
        self.assertEqual(restarted["generation"], started["generation"] + 1)
        self.assertEqual(restarted["events"], [])


if __name__ == "__main__":
    unittest.main()
