"""Deterministic differential tests and regressions for standard library APIs."""

from fractions import Fraction
from fnmatch import fnmatchcase
from http.server import BaseHTTPRequestHandler
from json import dumps
from math import ceil, floor, trunc
import os
from pathlib import Path
import subprocess
from struct import pack
import sys
import unittest
from unittest.mock import patch

from src.artifacts import work_directory
from src.vm.runner import Runner
from src.vm.system import SystemServices
from tests.harness import loopback_server, seeded_random
from tests.test_usability import execute

MIN = -(1 << 63)
MAX = (1 << 63) - 1


def _y_main(body):
    return "result::Status main() {\n" + "\n".join(body) + "\nreturn result::success();\n}"


def _at_scale(value, scale, mode):
    answer = (round, floor, ceil, trunc)[mode](value * 10**scale)
    return str(answer) if MIN <= answer <= MAX else "overflow"


def recursive_glob_contract(directory):
    root = directory / "tree🍐"
    names = (
        "a.log", "梨.log", "e\u0301.log", "🍐.log", ".hidden.log", "skip.txt", "case.LOG",
        "prefix-nested.log/干草.txt", "prefix-nested.log/suffix-甲.log",
        "nested🍐/道.log", "nested🍐/two/deep.log", "nested🍐/two/.data.log",
        "nested🍐/two/equals[1].log", "nested🍐/two/甲甲乙甲甲.txt",
        *(f"wide {index:02d}/报告.log" for index in range(24)),
    )
    for relative in names:
        entry = root / relative
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.touch()
    (root / ".hidden" / "all").mkdir(parents=True)
    (root / ".hidden" / "all" / "h.log").touch()
    (root / "empty").mkdir()

    all_paths = set(root.rglob("*"))
    expected = []
    cases = (("*.log", 0), ("*.log", 1), ("*.log", 2), ("*.log", -1),
             ("?.log", -1), ("*甲*甲.txt", -1), ("*suffix-?.log", -1), ("**.txt", -1),
             (".*", -1), ("none*?", -1), ("*" * 512, -1))
    calls = []
    for pattern, depth in cases:
        calls.append(f"check({dumps(pattern, ensure_ascii=False)},{depth})?;")
        paths = sorted(str(path) for path in all_paths
                       if fnmatchcase(path.name, pattern)
                       and (depth < 0 or len(path.relative_to(root).parts) <= depth + 1))
        expected.extend((str(len(paths)), *paths))
    exact = root / "nested🍐" / "two" / "equals[1].log"
    expected.extend(("1", str(exact), "false", "false", "false", "false", "false", "false"))
    source = r'''
        result::Status check(text pattern,int depth) {
            using auto root=path(SEARCH_ROOT)?;
            if(depth==0) {
                using auto direct=root.glob(pattern)?;
                using auto limited=root.rglob(pattern,max_depth=0)?;
                direct.sort()?; limited.sort()?;
                assert direct.size()==limited.size();
                int index=0;
                for(auto match in limited) {
                    using auto other=direct.get(index)?;
                    assert match==other.view();
                    index++;
                }
            }
            using auto matches=root.rglob(pattern,max_depth=depth)?;
            matches.sort()?;
            println(matches.size());
            for(auto match in matches) { println(match); }
            return result::success();
        }
        result::Status main() {
            CASES
            using auto root=path(SEARCH_ROOT)?;
            using auto exact=root.rglob("equals[1].log")?;
            println(exact.size());
            for(auto match in exact) { println(match); }
            println(root.rglob("").is_ok());
            auto oversized="*" * 513;
            println(root.rglob(oversized).is_ok());
            println(root.rglob("bad/path").is_ok());
            println(root.rglob("bad\0path").is_ok());
            println(root.rglob("*",max_depth=-2).is_ok());
            using auto missing=path(MISSING_ROOT)?;
            println(missing.rglob("*").is_ok());
            return result::success();
        }
    '''
    source = source.replace("CASES", "\n".join(calls))
    source = source.replace("SEARCH_ROOT", dumps(str(root), ensure_ascii=False))
    source = source.replace("MISSING_ROOT", dumps(str(root / "missing"), ensure_ascii=False))
    return source, "\n".join(expected) + "\n"


def recursive_glob_links_contract(directory):
    root = directory / "tree"
    outside = directory / "elsewhere"
    root.mkdir()
    outside.mkdir()
    (root / "visible.log").touch()
    (outside / "outside.log").touch()
    for link, target in ((root / "alias", outside), (root / "cycle", root)):
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            process = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                                     capture_output=True, timeout=10)
            if process.returncode:
                raise unittest.SkipTest("cannot create a local directory link for this test")
    source = r'''
        result::Status main() {
            using auto root=path(SEARCH_ROOT)?;
            using auto files=root.rglob("*.log")?;
            for(auto name in files) { println(name); }
            using auto visible_links=root.rglob("alias")?;
            println(visible_links.size());
            using auto entry=root / "alias";
            println(entry.mkdir(exist_ok=true).error().code);
            println(fs::mkdir(entry.view() + "/",exist_ok=true).error().code);
            return result::success();
        }
    '''
    return source.replace("SEARCH_ROOT", dumps(str(root))), f"{root / 'visible.log'}\n1\n-2\n-2\n"


MKDIR_CONTRACT = r'''
    result::Status main() {
        using auto home=args::get(0)?;
        using auto root=path(home.view())?;
        using auto first=root / "根🍐";
        using auto second=first / "子";
        using auto third=second / "孙";
        println(third.mkdir().error().code);
        println(first.exists()?);
        third.mkdir(parents=true)?;
        println(first.is_dir()?);
        println(second.is_dir()?);
        println(third.is_dir()?);
        println(third.mkdir(parents=true).error().code);
        third.mkdir(exist_ok=true)?;
        root.mkdir(parents=true,exist_ok=true)?;
        using auto named=root / "配置.txt";
        println(fs::mkdir(named.view(),exist_ok=true).error().code);
        using auto blocked=named / "child";
        println(blocked.mkdir(parents=true).is_ok());
        using auto trailing=root / "空";
        fs::mkdir(trailing.view() + "/")?;
        println(trailing.is_dir()?);
        println(fs::mkdir("").is_ok());
        println(fs::mkdir(home.view() + "/missing\0suffix",parents=true).is_ok());
        return result::success();
    }
'''
MKDIR_OUTPUT = "-3\nfalse\ntrue\ntrue\ntrue\n-4\n-2\nfalse\ntrue\nfalse\nfalse\n"


def mkdir_fixture(directory):
    directory.mkdir()
    (directory / "配置.txt").write_bytes(b"untouched")


def assert_mkdir_tree(test, directory):
    test.assertTrue((directory / "根🍐" / "子" / "孙").is_dir())
    test.assertTrue((directory / "空").is_dir())
    test.assertEqual((directory / "配置.txt").read_bytes(), b"untouched")
    test.assertEqual({item.name for item in directory.iterdir()}, {"配置.txt", "根🍐", "空"})


def path_method_contract(directory):
    original = directory / "原稿.旧版.json"
    original.write_bytes("中\0🍐".encode())
    source = r'''
        result::Status main() {
            auto file=path(INPUT_PATH)?;
            using auto folder=path(DIRECTORY_PATH)?;
            using auto name=file.name()?;
            using auto stem=file.stem()?;
            using auto suffix=file.suffix()?;
            println(name.view());
            println(stem.view());
            println(suffix.view());
            println(file.exists()?);
            println(file.is_file()?);
            println(file.is_dir()?);
            println(folder.is_dir()?);
            let details=file.stat()?;
            println(details.size());
            using auto removed=file.with_suffix("")?;
            using auto multi=file.with_suffix(".tar.gz")?;
            using auto renamed=file.with_name("新🍐.txt")?;
            println(removed.view());
            println(multi.view());
            println(renamed.view());
            println(renamed.exists()?);
            println(file.with_suffix("json").is_ok());
            println(file.with_suffix(".").is_ok());
            println(file.with_suffix(".bad/path").is_ok());
            println(file.with_name("a/b").is_ok());
            println(file.with_name("..").is_ok());
            println(file.with_name("zero\0name").is_ok());
            using auto dotfile=path(".配置")?;
            using auto next=dotfile.with_suffix(".测试")?;
            println(next.view());
            using auto root=path("/")?;
            println(root.with_name("new").is_ok());
            println(root.with_suffix(".txt").is_ok());
            file.close();
            println(name.view());
            return result::success();
        }
    '''
    source = source.replace("INPUT_PATH", dumps(str(original), ensure_ascii=False))
    source = source.replace("DIRECTORY_PATH", dumps(str(directory), ensure_ascii=False))
    expected = [
        original.name, original.stem, original.suffix, "true", "true", "false", "true",
        str(original.stat().st_size), str(original.with_suffix("")), str(original.with_suffix(".tar.gz")),
        str(original.with_name("新🍐.txt")), "false", "false", "false", "false", "false", "false", "false",
        ".配置.测试", "false", "false", original.name,
    ]
    return source, "\n".join(expected) + "\n"


def path_updates_contract(directory):
    source = directory / "原稿🍐.txt"
    destination = directory / "版本🧪.txt"
    blocker = directory / "目录"
    blocker.mkdir()
    source.write_bytes("更新🐈\n".encode())
    destination.write_bytes(b"previous")
    code = r'''
        result::Status main() {
            using auto source=fs::path(SOURCE)?;
            using auto destination=fs::path(DESTINATION)?;
            using auto blocker=fs::path(BLOCKER)?;

            println(fs::replace(source.view(),BLOCKER).is_ok());
            println(fs::replace(source.view(),ABSENT_CHILD).is_ok());
            println(fs::replace(source.view(),DESTINATION+"\0").is_ok());
            println(source.exists()?);
            using auto previous=destination.read_text()?;
            println(previous.view());

            using auto moved=source.replace(destination.view())?;
            assert moved.view()==destination.view();
            println(source.exists()?);
            using auto updated=moved.read_text()?;
            println(updated.view());
            println(fs::replace(SOURCE,DESTINATION).is_ok());

            println(fs::unlink(DESTINATION+"\0",missing_ok=true).is_ok());
            println(fs::unlink("",missing_ok=true).is_ok());
            println(moved.exists()?);
            println(blocker.unlink(missing_ok=true).is_ok());
            println(blocker.is_dir()?);

            moved.unlink()?;
            println(moved.exists()?);
            println(moved.unlink().error().code);
            println(moved.unlink(missing_ok=true).is_ok());

            source.write_text("fresh")?;
            fs::replace(source.view(),destination.view())?;
            using auto fresh=destination.read_text()?;
            println(fresh.view());
            fs::unlink(destination.view())?;
            return result::success();
        }
    '''
    for name, path in (("SOURCE", source), ("DESTINATION", destination), ("BLOCKER", blocker),
                       ("ABSENT_CHILD", directory / "不存在" / "子项")):
        code = code.replace(name, dumps(str(path), ensure_ascii=False))
    expected = (
        "false", "false", "false", "true", "previous", "false", "更新🐈\n", "false",
        "false", "false", "true", "false", "true", "false", "-2", "true", "fresh",
    )
    return code, "\n".join(expected) + "\n"


def directory_copy_retry_contract(directory):
    entry = "单项🍐.txt"
    (directory / entry).touch()
    source = r'''
        result::Status main() {
            using auto reader=fs::open_dir(DIRECTORY)?;
            println(reader.next().error().code);
            println(reader.name().is_ok());
            assert reader.next()?;
            println(reader.name()?);
            println(reader.is_file());
            println(reader.next()?);
            return result::success();
        }
    '''
    return source.replace("DIRECTORY", dumps(str(directory), ensure_ascii=False)), "-3\nfalse\n单项🍐.txt\ntrue\nfalse\n"


def path_bytes_contract(destination):
    source = r'''
        result::Status main() {
            using auto file=fs::path(DESTINATION)?;
            using auto borrowed=bytes::allocate(3)?;
            auto tail=borrowed.view().slice(1,2)?;
            tail.set(0,255)?;
            tail.set(1,10)?;
            file.write_bytes(tail)?;
            file.append_bytes(b"\x00\x80")?;
            println(file.read_text().is_ok());
            println(file.read_bytes(maximum=3).is_ok());
            using auto data=file.read_bytes(maximum=4)?;
            println(data.size());
            auto content=data.view();
            for(int index=0;index<data.size();index++) { println(content.get(index)?); }
            file.write_bytes(b"")?;
            using auto empty=file.read_bytes(maximum=0)?;
            println(empty.size());
            println(data.size());
            return result::success();
        }
    '''
    return source.replace("DESTINATION", dumps(str(destination), ensure_ascii=False)), "false\nfalse\n4\n255\n10\n0\n128\n0\n4\n"


def file_lines_contract(directory):
    contents = "\ufeff首🍐\r\n\n\r乙\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029终\0"
    data = contents.encode()
    names = {
        "INPUT_PATH": directory / "输入🍐.txt",
        "INVALID_PATH": directory / "坏编码.txt",
        "MISSING_PATH": directory / "缺失.txt",
        "FOLDER_PATH": directory / "目录",
        "COPY_PATH": directory / "保留行尾.txt",
        "CRLF_PATH": directory / "新行🍐.txt",
        "DEFAULT_PATH": directory / "默认换行.txt",
        "EMPTY_PATH": directory / "清空.txt",
        "RAW_PATH": directory / "原样.txt",
    }
    names["INPUT_PATH"].write_bytes(data)
    names["INVALID_PATH"].write_bytes(b"line\n\xff\n")
    names["FOLDER_PATH"].mkdir()
    (names["FOLDER_PATH"] / "original").write_bytes(b"keep")
    outputs = {
        names["COPY_PATH"]: data,
        names["CRLF_PATH"]: "雪\r\n\r\n终\0🍐\r\n".encode(),
        names["DEFAULT_PATH"]: "literal\n梨🍐\n".encode(),
        names["EMPTY_PATH"]: b"",
        names["RAW_PATH"]: "雪终\0🍐".encode(),
    }
    for path in outputs:
        path.write_bytes(b"before")

    source = r'''
        import std.collections as collections;
        void show(text value) {
            println(len(value));
            for(auto point in value) { println(point); }
        }

        result::Result<collections::TextList> detached() {
            using auto input=fs::path(INPUT_PATH)?;
            return input.read_lines(keepends=true,maximum=BYTE_LIMIT);
        }

        result::Status main() {
            using auto kept=detached()?;
            using auto plain=fs::read_lines(INPUT_PATH)?;
            println(kept.size());
            for(auto piece in kept) { show(piece); }
            println(plain.size());
            for(auto piece in plain) { show(piece); }
            println(fs::read_lines(INPUT_PATH, maximum=SHORT_LIMIT).is_ok());
            println(fs::read_lines(INPUT_PATH, maximum=-1).is_ok());
            println(fs::read_lines(INVALID_PATH).is_ok());
            println(fs::read_lines(MISSING_PATH).is_ok());
            println(fs::read_lines(FOLDER_PATH).is_ok());

            using auto joined=kept.join()?;
            fs::write_text(COPY_PATH,joined.view())?;
            using auto kept_last=kept.get(-1)?;
            show(kept_last.view());
            text rows[4]=[u8"ignored",u8"雪",u8"",u8"终\0🍐"];
            using auto output=fs::path(CRLF_PATH)?;
            output.write_lines(rows[1:],ending="\r\n")?;
            fs::write_lines(DEFAULT_PATH,["literal","梨🍐"])?;
            fs::write_lines(RAW_PATH,rows[1:],ending="")?;
            using auto blank=fs::path(EMPTY_PATH)?;
            blank.write_lines(rows[:0])?;
            using auto empty=blank.read_lines(maximum=0)?;
            println(empty.size());
            println(fs::write_lines(FOLDER_PATH,rows).is_ok());
            return result::success();
        }
    '''
    for marker, path in names.items():
        source = source.replace(marker, dumps(str(path), ensure_ascii=False))
    source = source.replace("BYTE_LIMIT", str(len(data))).replace("SHORT_LIMIT", str(len(data) - 1))

    def show_value(value):
        return [str(len(value)), *(str(ord(point)) for point in value)]

    expected = []
    for keep in (True, False):
        values = contents.splitlines(keepends=keep)
        expected.append(str(len(values)))
        for value in values:
            expected.extend(show_value(value))
    expected.extend(["false"] * 5)
    expected.extend(show_value(contents.splitlines(keepends=True)[-1]))
    expected.extend(("0", "false"))
    return source, "\n".join(expected) + "\n", outputs, names


def assert_file_lines_outputs(test, outputs, names):
    for path, expected in outputs.items():
        test.assertEqual(path.read_bytes(), expected)
    test.assertEqual((names["FOLDER_PATH"] / "original").read_bytes(), b"keep")
    parent = names["FOLDER_PATH"].parent
    test.assertEqual(list(parent.glob(".yc-tmp-*")) + list(parent.glob("~yc-tmp-*")), [])


def file_after_eof_contract(directory):
    destination = directory / "追加🍐.log"
    source = r'''
        import std.bytes as bytes;
        result::Status main() {
            using auto file=fs::path(DESTINATION)?;
            file.write_text("first\n")?;
            using auto reader=file.open()?;
            using auto first=reader.read_line()?;
            println(first.value()?);
            using auto eof=reader.read_line()?;
            println(eof.is_some());
            using auto still_eof=reader.read_line()?;
            println(still_eof.is_some());
            println(reader.position()?);

            file.append_text("后🍐\r\n")?;
            println(reader.read_line(6).error().code);
            println(reader.position()?);
            using auto appended=reader.read_line(7)?;
            println(appended.value()?);
            using auto line_end=reader.read_line(0)?;
            println(line_end.is_some());

            file.append_text("A\0B")?;
            using auto packed=bytes::allocate(3)?;
            println(reader.read_bytes(packed.view())?);
            println(packed.view().get(0)?);
            println(packed.view().get(1)?);
            println(packed.view().get(2)?);
            println(reader.read_bytes(packed.view())?);
            file.append_text("tail")?;
            using auto rest=reader.read_all(4)?;
            using auto decoded=text::from_utf8(rest.view())?;
            println(decoded.view());
            using auto final=reader.read_line(0)?;
            println(final.is_some());
            return result::success();
        }
    '''.replace("DESTINATION", dumps(str(destination), ensure_ascii=False))
    expected = "first\nfalse\nfalse\n6\n-2\n6\n后🍐\nfalse\n3\n65\n0\n66\n0\ntail\nfalse\n"
    return source, expected, destination


class LibraryReliabilityTests(unittest.TestCase):
    def test_path_methods_report_metadata_and_derive_names_without_touching_files(self):
        with work_directory("yc path methods ") as directory:
            source, expected = path_method_contract(directory)
            self.assertEqual(execute(source), expected)
            self.assertEqual([entry.name for entry in directory.iterdir()], ["原稿.旧版.json"])

    def test_typed_paths_replace_and_unlink_unicode_files_and_report_failures(self):
        with work_directory("yc-path-updates-") as directory:
            source, expected = path_updates_contract(directory)
            self.assertEqual(execute(source), expected)
            self.assertEqual([entry.name for entry in directory.iterdir()], ["目录"])

    def test_path_replace_keeps_both_files_when_acquiring_the_result_path_fails(self):
        with work_directory("yc-path-replace-allocation-") as directory:
            old = directory / "旧🍐.txt"
            destination = directory / "新🍐.txt"
            old.write_bytes(b"source")
            destination.write_bytes(b"previous")
            code = r'''
                result::Status main() {
                    using auto path=fs::path(SOURCE)?;
                    println(path.replace(DESTINATION).is_ok());
                    println(path.exists()?);
                    using auto previous=fs::read_text(DESTINATION)?;
                    println(previous.view());
                    using auto moved=path.replace(DESTINATION)?;
                    println(path.exists()?);
                    using auto current=moved.read_text()?;
                    println(current.view());
                    return result::success();
                }
            '''
            code = code.replace("SOURCE", dumps(str(old), ensure_ascii=False))
            code = code.replace("DESTINATION", dumps(str(destination), ensure_ascii=False))
            original = Runner._own_text
            copies = 0

            def fail_first_target(runner, value, owners):
                nonlocal copies
                if value.value == str(destination):
                    copies += 1
                    if copies == 1:
                        raise MemoryError()
                return original(runner, value, owners)

            with patch.object(Runner, "_own_text", fail_first_target):
                self.assertEqual(execute(code), "false\ntrue\nprevious\nfalse\nsource\n")
            self.assertEqual(copies, 2)
            self.assertFalse(old.exists())
            self.assertEqual(destination.read_bytes(), b"source")

    def test_typed_path_byte_methods_preserve_raw_bytes_and_honor_the_read_limit(self):
        with work_directory("yc-path-bytes-") as directory:
            destination = directory / "采样🍐.bin"
            source, expected = path_bytes_contract(destination)
            self.assertEqual(execute(source), expected)
            self.assertEqual(destination.read_bytes(), b"")

    def test_cwd_reports_missing_and_unencodable_directory_paths(self):
        source = _y_main(['println(fs::cwd().error().code);'])
        with patch("src.vm.runner.getcwd", side_effect=FileNotFoundError("working directory was removed")):
            self.assertEqual(execute(source), "-1\n")
        with patch("src.vm.runner.getcwd", return_value="/cwd-\udcff"):
            self.assertEqual(execute(source), "-2\n")

    def test_unlink_removes_a_file_link_without_removing_its_target(self):
        with work_directory("yc-unlink-link-") as directory:
            target = directory / "数据🍐.txt"
            target.write_bytes(b"keep")
            link = directory / "别名.txt"
            try:
                link.symlink_to(target)
            except OSError as error:
                if os.name != "nt":
                    raise
                self.skipTest(f"requires Windows symlink permission: {error}")
            source = _y_main([f"fs::unlink({dumps(str(link), ensure_ascii=False)})?;"])
            self.assertEqual(execute(source), "")
            self.assertFalse(link.exists())
            self.assertEqual(target.read_bytes(), b"keep")

    def test_directory_reader_retries_the_same_item_after_copy_allocation_fails(self):
        with work_directory("yc-directory-allocation-retry-") as directory:
            source, expected = directory_copy_retry_contract(directory)
            acquire = Runner._own_text
            attempts = 0

            def fail_first_copy(runner, value, owners):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise MemoryError()
                return acquire(runner, value, owners)

            with patch.object(Runner, "_own_text", fail_first_copy):
                self.assertEqual(execute(source), expected)
            self.assertEqual(attempts, 2)

    @unittest.skipIf(os.name == "nt", "requires a directory entry with raw non-UTF-8 bytes")
    def test_directory_reader_skips_invalid_names_and_keeps_other_entries(self):
        with work_directory("yc-directory-invalid-name-") as directory:
            valid = directory / "正常.txt"
            valid.touch()
            invalid = os.path.join(os.fsencode(directory), b"bad-\xff.txt")
            with open(invalid, "xb"):
                pass
            source = r'''
                result::Status main() {
                    using auto reader=fs::open_dir(DIRECTORY)?;
                    int invalid=0;
                    int valid=0;
                    int end=0;
                    for(int attempt=0;attempt<3;attempt++) {
                        auto current=reader.next();
                        if(!current.is_ok()) {
                            invalid++;
                            assert current.error().code==-2;
                            assert !reader.name().is_ok();
                        } elif(current.value()) {
                            assert reader.name()?=="正常.txt";
                            valid++;
                        } else { end++; }
                    }
                    println(invalid);
                    println(valid);
                    println(end);
                    return result::success();
                }
            '''
            source = source.replace("DIRECTORY", dumps(str(directory), ensure_ascii=False))
            self.assertEqual(execute(source), "1\n1\n1\n")

    def test_file_line_lists_use_unicode_boundaries_and_atomic_path_writes(self):
        with work_directory("yc file lines ") as directory:
            source, expected, outputs, names = file_lines_contract(directory)
            self.assertEqual(execute(source), expected)
            assert_file_lines_outputs(self, outputs, names)

    def test_same_open_reader_sees_an_appended_line_and_bytes_after_eof(self):
        with work_directory("yc file appended ") as directory:
            source, expected, destination = file_after_eof_contract(directory)
            self.assertEqual(execute(source), expected)
            self.assertEqual(destination.read_bytes(), "first\n后🍐\r\nA\0Btail".encode())

    def test_write_lines_preserves_the_previous_file_after_a_partial_buffer_failure(self):
        with work_directory("yc file lines retry ") as directory:
            destination = directory / ".保留🍐.txt"
            destination.write_bytes(b"original")
            source = r'''
                result::Status main() {
                    using auto file=fs::path(DESTINATION)?;
                    text values[3]=[u8"前🍐",u8"触发",u8"末"];
                    println(file.write_lines(values,ending="\r\n").is_ok());
                    using auto saved=file.read_text()?;
                    println(saved.view());
                    file.write_lines(values,ending="\r\n")?;
                    return result::success();
                }
            '''.replace("DESTINATION", dumps(str(destination), ensure_ascii=False))
            append = SystemServices.append_utf8_bytes
            staged = None

            def fail_once(system, handle, data):
                nonlocal staged
                if staged is None and data == "触发".encode():
                    buffer = system.buffers[handle]
                    staged = bytes(buffer.data[:buffer.size])
                    return -1
                return append(system, handle, data)

            with patch.object(SystemServices, "append_utf8_bytes", fail_once):
                self.assertEqual(execute(source), "false\noriginal\n")
            self.assertEqual(staged, "前🍐\r\n".encode())
            self.assertEqual(destination.read_bytes(), "前🍐\r\n触发\r\n末\r\n".encode())
            self.assertEqual(list(directory.iterdir()), [destination])

    def test_read_lines_retries_after_copying_a_partial_line_list_fails(self):
        with work_directory("yc file split retry ") as directory:
            fixture = directory / "条目🍐.txt"
            data = "首\n触发\n末"
            fixture.write_bytes(data.encode())
            source = r'''
                result::Status main() {
                    using auto file=fs::path(FIXTURE)?;
                    println(file.read_lines().is_ok());
                    using auto recovered=file.read_lines()?;
                    println(recovered.size());
                    for(auto line in recovered) { println(line); }
                    return result::success();
                }
            '''.replace("FIXTURE", dumps(str(fixture), ensure_ascii=False))
            own_text = Runner._own_text
            failed = False

            def fail_once(runner, value, owners):
                nonlocal failed
                if not failed and value.value == "触发":
                    failed = True
                    raise MemoryError()
                return own_text(runner, value, owners)

            with patch.object(Runner, "_own_text", fail_once):
                self.assertEqual(execute(source), "false\n3\n" + data + "\n")
            self.assertTrue(failed)
            self.assertEqual(fixture.read_bytes(), data.encode())

    def test_decimal_arithmetic_matches_exact_fraction_rounding(self):
        random = seeded_random(711)
        cases = [
            (MIN, 0, MIN, 0, 0),
            (MAX, 0, MAX, 0, 18),
            (922337203685477581, 0, MIN, 1, 0),
            (1000000000000000000, 18, 1000000000000000000, 18, 18),
            (0, 18, MIN, 18, 0),
            (MAX, 0, -1, 18, 18),
            (1, 18, MIN, 0, 18),
            (5, 1, -2, 0, 0),
            (-15, 1, 10, 1, 0),
            (25, 1, 10, 1, 0),
            (MAX, 18, MIN, 18, 16),
            (MIN, 18, 25, 1, 17),
        ]
        coefficients = [MIN, MIN + 1, -10**18, -3, -1, 0, 1, 2, 10**18, MAX - 1, MAX]
        scales = [0, 1, 8, 17, 18]
        cases.extend((random.choice(coefficients), random.choice(scales),
                      random.choice(coefficients) or 1, random.choice(scales), random.choice(scales))
                     for _ in range(20))
        checks, expected = [], []
        for a, a_scale, b, b_scale, scale in cases:
            left, right = Fraction(a, 10**a_scale), Fraction(b, 10**b_scale)
            for mode in range(4):
                checks.append(f"check({a},{a_scale},{b},{b_scale},{scale},{mode})?;")
                common = max(a_scale, b_scale)
                expected.extend((
                    _at_scale(left + right, common, mode),
                    _at_scale(left - right, common, mode),
                    _at_scale(left * right, scale, mode),
                    _at_scale(left / right, scale, mode),
                    _at_scale(left, scale, mode),
                ))
        source = """
        import std.decimal as decimal;
        void print_value(result::Result<decimal::Decimal> number) {
            if(number.is_ok()) { auto value=number.value(); println(value.units()); }
            else { println("overflow"); }
        }
        result::Status check(int a,int a_scale,int b,int b_scale,int scale,int mode) {
            auto left=decimal::from_units(a,a_scale)?;
            auto right=decimal::from_units(b,b_scale)?;
            print_value(left.add(right));
            print_value(left.subtract(right));
            print_value(left.multiply(right,scale,mode));
            print_value(left.divide(right,scale,mode));
            print_value(left.quantize(scale,mode));
            return result::success();
        }
        """
        actual = execute(source + _y_main(checks)).splitlines()
        self.assertEqual(len(actual), len(expected))
        for position, (received, wanted) in enumerate(zip(actual, expected)):
            if received != wanted:
                self.fail(f"{checks[position//5]} operation {position%5}: expected {wanted}, got {received}")

    def test_big_integer_conversion_and_signed_division(self):
        random = seeded_random(743)
        numbers = [MIN, MIN + 1, -10**18, -1, 0, 1, 10**18, MAX]
        numbers += [random.randrange(MIN, MAX + 1) for _ in range(12)]
        pairs = [(0, 1), (MAX, MIN), (MIN, -1), (10**68 + 3, -(10**21 - 1)),
                 (-10**52, 999999999), (-1, 10**28)]
        pairs += [(random.randrange(-10**36, 10**36), random.randrange(-10**18, 10**18) or 1)
                  for _ in range(9)]
        checks = [f"roundtrip({value})?;" for value in numbers]
        expected = [str(value) for value in numbers]
        for a, b in pairs:
            quotient = abs(a) // abs(b)
            if (a < 0) != (b < 0):
                quotient = -quotient
            checks.append(f'operators("{a}","{b}")?;')
            expected.extend(map(str, (a + b, a - b, a * b, quotient, a - quotient * b)))
        checks.extend([f'outside("{MIN-1}")?;', f'outside("{MAX+1}")?;'])
        expected.extend(["false", "false"])
        source = """
        import std.bigint as bigint;
        result::Status roundtrip(int input) {
            using auto value=bigint::from_int(input)?;
            println(value.to_int()?);
            return result::success();
        }
        result::Status outside(text source) {
            using auto value=bigint::parse(source)?;
            println(value.to_int().is_ok());
            return result::success();
        }
        result::Status operators(text a,text b) {
            using auto left=bigint::parse(a)?;
            using auto right=bigint::parse(b)?;
            using auto sum=left.add(right.view())?;
            using auto difference=left.subtract(right.view())?;
            using auto product=left.multiply(right.view())?;
            using auto quotient=left.divide(right.view())?;
            using auto remainder=left.remainder(right.view())?;
            using auto shown_sum=sum.format()?;
            using auto shown_difference=difference.format()?;
            using auto shown_product=product.format()?;
            using auto shown_quotient=quotient.format()?;
            using auto shown_remainder=remainder.format()?;
            println(shown_sum.view());
            println(shown_difference.view());
            println(shown_product.view());
            println(shown_quotient.view());
            println(shown_remainder.view());
            return result::success();
        }
        """
        self.assertEqual(execute(source + _y_main(checks)).splitlines(), expected)

    def test_big_integer_view_reads_complete_value_after_replacement(self):
        source = '''
        import std.bigint as big;
        result::Status main() {
            using auto number=big::from_int(-1234567890)?;
            auto view=number.view();
            number.set_from_int(5)?;
            println(view.to_int()?);
            number.set_from_decimal("-98765432123456789")?;
            println(view.to_int()?);
            println(number.set_from_decimal("no digits").is_ok());
            println(view.to_int()?);
            number.set_from_int(0)?;
            println(view.to_int()?);
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "5\n-98765432123456789\nfalse\n-98765432123456789\n0\n")

    def test_copy_is_overlap_safe_in_both_directions(self):
        source = '''
        #include <array.y>
        int main() {
            auto data=[1,2,3,4,5];
            array_copy(&data[1],data,4);
            for(auto value in data) { println(value); }
            array_copy(data,&data[1],4);
            for(auto value in data) { println(value); }
            return 0;
        }
        '''
        self.assertEqual(execute(source), "1\n1\n2\n3\n4\n1\n2\n3\n4\n4\n")

    def test_child_path_validates_windows_names_without_restricting_posix(self):
        source = r'''
        int main() {
            println(fs::child_path("root","a?b").is_ok());
            println(fs::child_path("root","nUl.txt").is_ok());
            println(fs::child_path("root","COM¹").is_ok());
            println(fs::child_path("root","report.").is_ok());
            println(fs::child_path("root","report ").is_ok());
            println(fs::child_path("root","a\u0007b").is_ok());
            println(fs::child_path("root","NUL .txt").is_ok());
            println(fs::child_path("root","LpT2  .log").is_ok());
            println(fs::child_path("root","ConIn$").is_ok());
            println(fs::child_path("root","conOUT$.bak").is_ok());
            println(fs::child_path("root","COM0.txt").is_ok());
            println(fs::child_path("root",".env").is_ok());
            println(fs::child_path("root","备 忘.txt").is_ok());
            println(fs::child_path("root","CON IN$.txt").is_ok());
            println(fs::child_path("root","NUL X.txt").is_ok());
            println(fs::child_path("root","two/names").is_ok());
            return 0;
        }
        '''
        first = "false" if os.name == "nt" else "true"
        self.assertEqual(execute(source).splitlines(), [first] * 10 + ["true"] * 5 + ["false"])

    def test_directory_reader_has_no_entry_after_exhaustion(self):
        with work_directory("yc-library-directory-") as root:
            (root / "梨.txt").write_text("fruit", encoding="utf-8")
            (root / "空目录").mkdir()
            source = """
            result::Status main() {
                using auto directory=fs::open_dir(ROOT)?;
                while(directory.next()?) {
                    auto name=directory.name()?;
                    if(name=="梨.txt") { println(directory.is_file()); }
                    if(name=="空目录") { println(directory.is_dir()); }
                }
                println(directory.next()?);
                println(directory.name().is_ok());
                println(directory.is_file());
                println(directory.is_dir());
                return result::success();
            }
            """.replace("ROOT", dumps(root.as_posix(), ensure_ascii=False))
            self.assertEqual(execute(source, root / "main.y"), "true\ntrue\nfalse\nfalse\nfalse\nfalse\n")

    def test_recursive_glob_matches_python_name_patterns_and_depths(self):
        with work_directory("yc glob tree ") as directory:
            source, expected = recursive_glob_contract(directory)
            self.assertEqual(execute(source, directory / "main.y"), expected)

    def test_recursive_glob_returns_links_without_descending_into_them(self):
        with work_directory("yc glob links ") as directory:
            source, expected = recursive_glob_links_contract(directory)
            self.assertEqual(execute(source, directory / "main.y"), expected)

    def test_recursive_glob_closes_each_directory_even_during_allocation_failure(self):
        with work_directory("yc glob retry ") as directory:
            root = directory / "root"
            child = root / "nested"
            child.mkdir(parents=True)
            (root / "saved.log").touch()
            failed_path = child / "nested.log"
            failed_path.touch()
            source = """
                result::Status main() {
                    using auto root=path(SEARCH_ROOT)?;
                    using auto earlier=root.glob("*.log")?;
                    println(root.rglob("*.log").is_ok());
                    using auto repaired=root.rglob("*.log")?;
                    println(earlier.size());
                    println(repaired.size());
                    return result::success();
                }
            """.replace("SEARCH_ROOT", dumps(str(root)))
            own_text = Runner._own_text
            open_directory = SystemServices._open_directory
            failed = False
            peak = 0

            def fail_candidate(runner, value, owners):
                nonlocal failed
                if not failed and value.value == str(failed_path):
                    failed = True
                    raise MemoryError()
                return own_text(runner, value, owners)

            def count_open(system, path):
                nonlocal peak
                handle = open_directory(system, path)
                peak = max(peak, len(system.directories))
                return handle

            with patch.object(Runner, "_own_text", fail_candidate), \
                    patch.object(SystemServices, "_open_directory", count_open):
                self.assertEqual(execute(source, directory / "main.y"), "false\n1\n2\n")
            self.assertTrue(failed)
            self.assertEqual(peak, 1)

    def test_directory_creation_handles_missing_parents_and_file_collisions(self):
        with work_directory("yc mkdir ") as directory:
            root = directory / "试验"
            mkdir_fixture(root)
            self.assertEqual(execute(MKDIR_CONTRACT, program_args=(str(root),)), MKDIR_OUTPUT)
            assert_mkdir_tree(self, root)

    def test_reader_restores_the_position_after_line_errors(self):
        with work_directory("yc-library-line-") as root:
            data = root / "lines.bin"
            data.write_bytes(b"abc\r\n\n\xff\nlast")
            source = """
            import std.bytes as bytes;
            result::Status main() {
                using auto reader=fs::open(INPUT)?;
                auto rejected=reader.read_line(2);
                println(rejected.error().code);
                using auto first=reader.read_line(3)?;
                println(first.value()?);
                using auto empty=reader.read_line(0)?;
                println(empty.is_some());
                println(len(empty.value()?));
                auto invalid=reader.read_line();
                println(invalid.error().code);
                using auto raw=bytes::allocate(2)?;
                println(reader.read(raw.view())?);
                println(raw.view().get(0)?);
                println(raw.view().get(1)?);
                using auto last=reader.read_line(4)?;
                println(last.value()?);
                using auto eof=reader.read_line(0)?;
                println(eof.is_some());
                return result::success();
            }
            """.replace("INPUT", dumps(data.as_posix()))
            self.assertEqual(execute(source, root / "main.y"), "-2\nabc\ntrue\n0\n-3\n2\n255\n10\nlast\nfalse\n")

    def test_http_fixed_length_truncation_is_reported_as_an_error(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(404 if self.path == "/missing" else 200)
                self.send_header("Content-Length", "12")
                self.end_headers()
                self.wfile.write(b"abc")

            def log_message(self, *args):
                pass

        with loopback_server(Handler) as address:
            source = """
            import std.http as http;
            import std.bytes as bytes;
            result::Status check(text url) {
                using auto reply=http::get(url)?;
                using auto buffer=bytes::allocate(2)?;
                println(reply.status());
                try {
                    while(reply.read(buffer.view())?>0) {}
                    println("reported EOF");
                } catch(result::Error failure) {
                    println("reported error");
                }
                return result::success();
            }
            """ + _y_main([f'check("{address}/")?;', f'check("{address}/missing")?;'])
            self.assertEqual(execute(source), "200\nreported error\n404\nreported error\n")

    def test_channel_drains_before_eof_and_preserves_record_bits(self):
        source = """
        import std.task as task;
        data class Reading { int id; real measurement; bool accepted; };
        result::Status main() {
            using auto channel=task::open<Reading>(2)?;
            auto timeout=channel.receive(0);
            println(timeout.error().code);
            channel.send(Reading(-2,-0.0,true))?;
            channel.send(Reading(5,2.5,false))?;
            channel.seal()?;
            println(channel.send(Reading(9,0.0,false)).is_ok());
            auto first=channel.receive(0)?;
            auto reading=first.value();
            println(f"{reading.id}:{reading.accepted}:{real_bits(reading.measurement)}");
            auto second=channel.receive(0)?;
            reading=second.value();
            println(f"{reading.id}:{reading.accepted}:{reading.measurement}");
            auto drained=channel.receive(0)?;
            println(drained.is_some());
            return result::success();
        }
        """
        self.assertEqual(execute(source), "-2\nfalse\n-2:true:-9223372036854775808\n5:false:2.5\nfalse\n")

    def test_process_keeps_the_last_capture_after_a_failed_start(self):
        with work_directory("yc-library-process-") as root:
            command = [sys.executable, "-c", "print('retained')"]
            missing = [str(root / "does-not-exist.exe")]
            source = '''
            import std.process as process;
            import std.text as strings;
            result::Status main() {
                using auto captured=process::Completed();
                text good[3]=GOOD;
                captured.capture(good,15000,32)?;
                text missing[1]=MISSING;
                println(captured.capture(missing,15000,32).is_ok());
                println(captured.status());
                using auto decoded=strings::from_utf8(captured.stdout()?)?;
                using auto stripped=strings::trim(decoded.view())?;
                println(stripped.view());
                return result::success();
            }
            '''.replace("GOOD", dumps(command, ensure_ascii=False)).replace(
                "MISSING", dumps(missing, ensure_ascii=False))
            self.assertEqual(execute(source, root / "main.y"), "false\n0\nretained\n")

    def test_timezone_uses_full_names_and_exact_transition_boundaries(self):
        source = r'''
        import std.zoneinfo as zone;
        result::Status main() {
            println(zone::at(u8"UTC\0",0).is_ok());
            println(zone::at("",0).is_ok());
            println(zone::at("Unknown/Zone",0).is_ok());
            auto utc=zone::at("UTC",-1)?;
            println(utc.local.millisecond);
            auto winter=zone::at("America/New_York",1710053999999)?;
            auto summer=zone::at("America/New_York",1710054000000)?;
            println(f"{winter.offset_seconds}:{winter.local.hour}:{winter.local.minute}:{winter.daylight}");
            println(f"{summer.offset_seconds}:{summer.local.hour}:{summer.local.minute}:{summer.daylight}");
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "false\nfalse\nfalse\n999\n-18000:1:59:false\n-14400:3:0:true\n")

    def test_seeded_random_sampling_and_shuffle_match_reference(self):
        period = 2147483646
        state = MIN % period or period

        def advance():
            nonlocal state
            state = state * 48271 % 2147483647
            return state

        def below(upper):
            limit = period - period % upper
            while True:
                value = advance() - 1
                if value < limit:
                    return value % upper

        expected = ["false", *[str(advance()) for _ in range(8)]]
        values = list(range(10))
        for index in range(len(values) - 1, 0, -1):
            other = below(index + 1)
            values[index], values[other] = values[other], values[index]
        expected.extend(map(str, values))
        selected = []
        for index, item in enumerate(values):
            if len(selected) == 3:
                break
            if below(len(values) - index) < 3 - len(selected):
                selected.append(item)
        expected.extend(map(str, selected))
        expected.append(str(values[below(len(values))]))
        source = '''
        import std.random as random;
        result::Status main() {
            auto rng=random::Random(-9223372036854775808);
            println(rng.below(0).is_ok());
            for(auto index in range(8)) { println(rng.next()); }
            auto data=[0,1,2,3,4,5,6,7,8,9];
            rng.shuffle(data)?;
            for(auto value in data) { println(value); }
            int sample[3];
            rng.sample_into(data,sample)?;
            for(auto value in sample) { println(value); }
            println(rng.choice(data)?);
            return result::success();
        }
        '''
        self.assertEqual(execute(source).splitlines(), expected)

    def test_random_bounds_rejection_and_invalid_calls_preserve_sequence(self):
        period = 2147483646
        modulus = period + 1
        seeds = [MIN, MIN + 1, -period, -1, 0, 1, period, period + 1, MAX]
        seed_source = seeded_random(519911)
        seeds += [seed_source.randint(MIN, MAX) for _ in range(22)]
        bounds = (1, 2, 3, 1073741824, period - 1, period)
        checks = [f"check({seed})?;" for seed in seeds]
        wanted = []
        rejections = 0
        for seed in seeds:
            state = seed % period or period
            wanted.extend(("false", "false", "false", "false", "8675309"))
            for upper in bounds:
                limit = period - period % upper
                while True:
                    state = state * 48271 % modulus
                    if state - 1 < limit:
                        break
                    rejections += 1
                wanted.append(str((state - 1) % upper))
            wanted.append(str(state * 48271 % modulus))
        self.assertGreater(rejections, 0)
        wanted.extend(("48271", "48271"))
        source = '''
        import std.random as random;
        result::Status check(int seed) {
            auto rng=random::Random(seed);
            auto data=[4,8,15,16,23,42];
            auto empty=slice(data,0,0);
            int too_big[7];
            too_big[0]=8675309;
            println(rng.below(0).is_ok());
            println(rng.below(2147483647).is_ok());
            println(rng.choice(empty).is_ok());
            println(rng.sample_into(data,too_big).is_ok());
            println(too_big[0]);
            rng.shuffle(empty)?;
            rng.sample_into(data,empty)?;
            auto bounds=[1,2,3,1073741824,2147483645,2147483646];
            for(auto upper in bounds) { println(rng.below(upper)?); }
            println(rng.next());
            return result::success();
        }
        '''
        program = source + _y_main([*checks, "random::Random unseeded;", "auto seeded=random::Random(1);",
                                    "println(unseeded.next());", "println(seeded.next());"])
        self.assertEqual(execute(program).splitlines(), wanted)

    def test_worker_shares_a_bounded_channel_and_cancels_cooperatively(self):
        source = '''
        #include <system.y>
        #include <thread.y>
        import std.task as task;
        int produce(int handle) {
            auto input=task::Channel<int>(handle);
            if(!input.send(7).is_ok() || !input.send(9).is_ok()) { return -1; }
            if(!input.seal().is_ok()) { return -2; }
            return 0;
        }
        int cooperative(int token) {
            while(!task::cancelled(token)) { sleep_millis(1); }
            return 71;
        }
        result::Status main() {
            using auto channel=task::open<int>(1)?;
            int worker=thread_start(&produce,channel.id());
            if(worker<=0) { return result::failure(-1); }
            auto first=channel.receive(5000)?;
            auto second=channel.receive(5000)?;
            auto done=channel.receive(5000)?;
            int joined[1];
            println(first.value());
            println(second.value());
            println(done.is_some());
            println(thread_join(worker,joined));
            println(joined[0]);

            using auto workers=task::TaskGroup();
            int index=workers.start(&cooperative)?;
            workers.cancel()?;
            workers.wait()?;
            println(workers.value(index)?);
            println(workers.start(&cooperative).is_ok());
            return result::success();
        }
        '''
        self.assertEqual(execute(source), "7\n9\nfalse\n0\n0\n71\nfalse\n")

    def test_binary_format_matches_python_in_both_byte_orders(self):
        random = seeded_random(728)
        cases = [(-128, 255, -32768, 65535, -2147483648, 4294967295, MIN),
                 (127, 0, 32767, 0, 2147483647, 0, MAX)]
        cases.extend((random.randrange(-128, 128), random.randrange(256),
                      random.randrange(-32768, 32768), random.randrange(65536),
                      random.randrange(-2147483648, 2147483648), random.randrange(4294967296),
                      random.randrange(MIN, MAX + 1))
                     for _ in range(8))
        statements, expected = [], []
        for endian in "<>":
            layout = f"{endian}bBhHiIq"
            for values in cases:
                arguments = ",".join(str(value) for value in values)
                statements.append(f'check("{layout}",[{arguments}])?;')
                expected.extend(map(str, pack(layout, *values)))
                expected.extend(map(str, values))
        statements += [
            'println(binary::pack("<b",[128]).is_ok());',
            r'println(binary::unpack(">H",b"\x00").is_ok());',
            'println(binary::size("=I").is_ok());',
        ]
        source = '''
        import std.binary as binary;
        result::Status check(text layout, const int values[]) {
            using auto encoded=binary::pack(layout,values)?;
            auto body=encoded.view();
            for(auto value in body) { println(value); }
            using auto decoded=binary::unpack(layout,body)?;
            for(auto value in decoded) { println(value); }
            return result::success();
        }
        '''
        expected += ["false", "false", "false"]
        self.assertEqual(execute(source + _y_main(statements)).splitlines(), expected)

    def test_unicode_replacement_and_search_match_python(self):
        random = seeded_random(517)
        alphabet = "a山🧪\0"
        checks, expected = [], []
        for index in range(40):
            source = "".join(random.choice(alphabet) for _ in range(random.randrange(20)))
            source = f"{source}🧪山" if index % 3 == 0 else source
            old = ("", "🧪", "🧪山", "\0", "aa", "山", "absent")[index % 7]
            new = ("", "石", "🧪a", "\0\0")[index % 4]
            count = (-11, -1, 0, 1, 4)[index % 5]
            args = ",".join(dumps(value, ensure_ascii=False) for value in (source, old, new))
            checks.append(f"check({args},{count})?;")
            expected.extend((str(source.find(old)), source.replace(old, new, count)))
        source = '''
        import std.text as strings;
        result::Status check(text source,text old,text replacement,int count) {
            println(strings::find(source,old).value_or(-1));
            using auto changed=strings::replace(source,old,replacement,count)?;
            println(changed.view());
            return result::success();
        }
        '''
        self.assertEqual(execute(source + _y_main(checks)).splitlines(), expected)

    def test_dict_survives_rehash_tombstone_reuse_and_clearing(self):
        random = seeded_random(983)
        keys = ["", "梨", "山", "alpha", "a\0b"] + [f"key-{i}" for i in range(27)]
        model = {}
        statements, expected = ["using auto values=dict<int>();"], []
        for step in range(240):
            key = random.choice(keys)
            literal = dumps(key, ensure_ascii=False)
            operation = random.randrange(6)
            if step and step % 70 == 0:
                model.clear()
                statements.append("values.clear();")
            if operation in {0, 1, 2}:
                value = random.randrange(-5000, 5001)
                model[key] = value
                statements.append(f"values.set({literal},{value})?;")
            elif operation == 3:
                expected.append(str(key in model).lower())
                model.pop(key, None)
                statements.append(f"println(values.remove({literal}));")
            elif operation == 4:
                expected.append(str(model.get(key, 9000)))
                statements.append(f"println(values.get({literal}).value_or(9000));")
            else:
                expected.append(str(len(model)))
                statements.append("println(len(values));")
        for key in keys:
            expected.append(str(model.get(key, 9000)))
            statements.append(f"println(values.get({dumps(key, ensure_ascii=False)}).value_or(9000));")
        self.assertEqual(execute(_y_main(statements)).splitlines(), expected)


if __name__ == "__main__":
    unittest.main()
