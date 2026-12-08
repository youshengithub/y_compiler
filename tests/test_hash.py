"""SHA-256 vectors, incremental state, and allocation/read failure behavior."""

from hashlib import sha256
import unittest
from unittest.mock import patch

from src.vm.system import SystemServices
from tests.harness import seeded_random
from tests.test_usability import execute


def _literal(data):
    return 'b"' + "".join(f"\\x{value:02x}" for value in data) + '"'


def sha256_reference_program():
    random = seeded_random(6297)
    values = [b"", b"abc", b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", bytes(range(256))]
    values.extend(random.randbytes(count) for count in
                  (1, 2, 7, 31, 54, 55, 56, 57, 62, 63, 64, 65, 119, 120, 127, 128, 129, 191, 192, 513))
    calls, expected = [], []
    for data in values:
        first, second = sorted((random.randrange(len(data)+1), random.randrange(len(data)+1)))
        calls.append(f"check({_literal(data)},{first},{second})?;")
        expected.extend((sha256(data).hexdigest(), sha256(data[:first]).hexdigest(),
                         sha256(data[:second]+b"\0alt").hexdigest(), sha256(data).hexdigest(),
                         sha256(data).hexdigest().upper(), "32", sha256().hexdigest()))

    source = r'''
        result::Status check(bytes::Span source,int first,int second) {
            using auto direct=hash::sha256(source)?;
            println(direct.view());
            auto incremental=hash::Sha256();
            incremental.update(source.slice(0,first)?)?;
            using auto partial=incremental.hexdigest()?;
            incremental.update(source.slice(first,second-first)?)?;
            auto branch=incremental;
            branch.update(b"\0alt")?;
            using auto alternate=branch.hexdigest()?;
            incremental.update(source.slice(second,source.size()-second)?)?;
            using auto from_chunks=incremental.hexdigest()?;
            using auto raw=incremental.digest()?;
            using auto encoded=encoding::to_hex(raw.view(),uppercase=true)?;
            incremental.reset();
            using auto reset=incremental.hexdigest()?;
            println(partial.view());
            println(alternate.view());
            println(from_chunks.view());
            println(encoded.view());
            println(raw.size());
            println(reset.view());
            return result::success();
        }
        result::Status main() {
            CASES
            using auto text_digest=hash::sha256("梨🍐\0e\u0301")?;
            println(text_digest.view());
            using auto chunked=bytes::allocate(4097)?;
            chunked.view().set(4095,255)?;
            chunked.view().set(4096,128)?;
            using auto long_digest=hash::sha256(chunked.view())?;
            println(long_digest.view());
            return result::success();
        }
    '''
    expected.extend((sha256("梨🍐\0e\u0301".encode()).hexdigest(), sha256(bytes(4095) + b"\xff\x80").hexdigest()))
    return source.replace("CASES", "\n".join(calls)), "\n".join(expected) + "\n"


class HashTests(unittest.TestCase):
    def test_sha256_matches_hashlib_and_published_fixed_results(self):
        self.assertEqual(
            execute('result::Status main(){using auto value=hash::sha256("abc")?;'
                    'println(value.view());return result::success();}'),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\n",
        )
        source, expected = sha256_reference_program()
        self.assertEqual(execute(source), expected)

    def test_sha256_keeps_current_state_on_second_chunk_read_failure(self):
        source = r'''
            result::Status main() {
                using auto payload=bytes::allocate(4100)?;
                auto stream=hash::Sha256();
                stream.update("prefix")?;
                using auto before=stream.hexdigest()?;
                println(stream.update(payload.view()).is_ok());
                using auto after=stream.hexdigest()?;
                println(before.view());
                println(after.view());
                stream.update(payload.view())?;
                using auto repaired=stream.hexdigest()?;
                println(repaired.view());
                return result::success();
            }
        '''
        call = SystemServices._buffer_call
        injected = []

        def fail_once(system, memory, arguments):
            operation, _, offset, _, count = arguments
            if (operation, offset, count) == (5, 4096, 4) and not injected:
                injected.append(offset)
                return -1
            return call(system, memory, arguments)

        before = sha256(b"prefix").hexdigest()
        repaired = sha256(b"prefix" + bytes(4100)).hexdigest()
        with patch.object(SystemServices, "_buffer_call", fail_once):
            self.assertEqual(execute(source), f"false\n{before}\n{before}\n{repaired}\n")
        self.assertEqual(injected, [4096])
