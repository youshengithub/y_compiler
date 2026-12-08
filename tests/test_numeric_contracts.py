"""Signed integer, decimal text, and range boundaries."""

from itertools import product
from json import dumps
from math import factorial, gcd, lcm
from struct import pack, unpack
import unittest

from tests.harness import seeded_random
from tests.test_usability import execute


MIN = -(1 << 63)
MAX = (1 << 63) - 1
SENTINEL = 4711


def checked(value):
    return str(value) if MIN <= value <= MAX else "error:-1"


def checked_cell(value):
    return f"1:{value}" if MIN <= value <= MAX else f"0:{SENTINEL}"


def fixed(coefficient, places):
    digits = str(abs(coefficient)).zfill(places + 1)
    if places:
        digits = digits[:-places] + "." + digits[-places:]
    return ("-" if coefficient < 0 else "") + digits


PRINT_RESULT = '''
    void print_result(result::Result<int> value) {
        if(value.is_ok()) { println(value.value()); }
        else { println(f"error:{value.error().code}"); }
    }
'''


def run(helpers, statements):
    program = helpers + "\nresult::Status main() {\n" + "\n".join(statements) + "\nreturn result::success();\n}"
    return execute(program).splitlines()


def random64_reference(seed):
    mask = (1 << 64) - 1
    state = seed & mask
    while True:
        state = (state + 0x9E3779B97F4A7C15) & mask
        bits = ((state ^ (state >> 30)) * 0xBF58476D1CE4E5B9) & mask
        bits = ((bits ^ (bits >> 27)) * 0x94D049BB133111EB) & mask
        yield bits ^ (bits >> 31)


def random64_contract():
    random = seeded_random(513920)
    seeds = [0, 1, -1, MIN, MAX, *[random.randrange(MIN, MAX+1) for _ in range(14)]]
    bounds = (1, 2, 7, 2147483647, (1 << 62)+1, MAX)
    ranges = ((MIN, MAX), (0, MAX), (MIN, -1), (MIN, 0), (-100, 100),
              (MIN, MIN+4), (MAX-4, MAX), (1, MAX), (7, 7))
    commands = []
    expected = []

    def signed(bits):
        return bits if bits <= MAX else bits - (1 << 64)

    def below(stream, upper):
        limit = (1 << 63) - ((1 << 63) % upper)
        candidate = next(stream) & MAX
        while candidate >= limit:
            candidate = next(stream) & MAX
        return candidate % upper

    for seed in seeds:
        stream = random64_reference(seed)
        commands += ["{", f"auto rng=random::Random64({seed});"]
        for _ in range(5):
            commands.append("println(rng.next());")
            expected.append(str(signed(next(stream))))
        for bound in bounds:
            commands.append(f"println(rng.below({bound})?);")
            expected.append(str(below(stream,bound)))
        for first, last in ranges:
            commands.append(f"println(rng.randint({first},{last})?);")
            count = last - first + 1
            if count == 1:
                selected = first
            elif count > MAX:
                selected = signed(next(stream))
                while not first <= selected <= last:
                    selected = signed(next(stream))
            else:
                selected = first + below(stream,count)
            expected.append(str(selected))
        commands += [
            "println(rng.below(0).is_ok());",
            "println(rng.randint(20,-20).is_ok());",
            "println(real_bits(rng.unit()));",
            "println(real_bits(rng.unit()));",
            "}",
        ]
        expected += ["false", "false"]
        for _ in range(2):
            fraction = (next(stream) >> 11) / (1 << 53)
            expected.append(str(unpack("<Q",pack("<d",fraction))[0]))
    source = "result::Status main() {\n" + "\n".join(commands) + "\nreturn result::success();\n}\n"
    return source, "\n".join(expected) + "\n"


class NumericContractTests(unittest.TestCase):
    def test_random64_matches_splitmix_reference_and_covers_the_whole_signed_range(self):
        program, expected = random64_contract()
        self.assertEqual(execute(program), expected)

    def check_lines(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for index, (got, wanted) in enumerate(zip(actual, expected, strict=True)):
            with self.subTest(assertion=index):
                self.assertEqual(got, wanted)

    def test_checked_arithmetic_matches_exact_integers_and_preserves_failed_destinations(self):
        bounds = [MIN, MIN + 1, -3037000500, -19, -2, -1, 0, 1, 2, 19, 3037000499, 3037000500, MAX - 1, MAX]
        random = seeded_random(290112)
        cases = list(product(bounds, repeat=2))
        cases.extend((random.randrange(MIN, MAX + 1), random.randrange(MIN, MAX + 1)) for _ in range(34))
        checks = [f"check({left},{right});" for left, right in cases]
        expected = []
        for left, right in cases:
            expected.extend(checked(value) for value in (left + right, left - right, left * right))
            expected.append(checked(left // right) if right else "error:-2")
            expected.append(checked(left % right) if right else "error:-2")
            expected.extend((checked(gcd(left, right)), checked(lcm(left, right))))
            expected.extend((checked_cell(gcd(left, right)), checked_cell(lcm(left, right))))
        actual = run('''
            #include <checked_math.y>
            ''' + PRINT_RESULT + '''
            void check(int left,int right) {
                print_result(math::checked_add(left,right));
                print_result(math::checked_subtract(left,right));
                print_result(math::checked_multiply(left,right));
                print_result(math::checked_divide(left,right));
                print_result(math::checked_modulo(left,right));
                print_result(math::checked_gcd(left,right));
                print_result(math::checked_lcm(left,right));
                int saved=4711;
                int ok=checked::gcd(left,right,&saved);
                println(f"{ok}:{saved}");
                saved=4711;
                ok=checked::lcm(left,right,&saved);
                println(f"{ok}:{saved}");
            }
            ''', checks)
        self.check_lines(actual, expected)

    def test_checked_exponentiation_and_factorial_cover_signed_limits(self):
        cases = product((MIN, -127, -2, -1, 0, 1, 2, 127, MAX),
                        (MIN, -1, 0, 1, 2, 3, 7, 17, 62, 63, 64, MAX))
        checks, expected = [], []
        for base, exponent in cases:
            checks.append(f"pow_check({base},{exponent});")
            if exponent < 0:
                expected.extend(("error:-3", f"0:{SENTINEL}"))
            elif abs(base) >= 2 and exponent > 63:
                expected.extend(("error:-1", f"0:{SENTINEL}"))
            else:
                result = base ** exponent
                expected.extend((checked(result), checked_cell(result)))
        for value in [MIN, -1, *range(24), MAX]:
            checks.append(f"fact_check({value});")
            if value < 0:
                expected.extend(("error:-3", f"0:{SENTINEL}"))
            elif value > 20:
                expected.extend(("error:-1", f"0:{SENTINEL}"))
            else:
                expected.extend((checked(factorial(value)), checked_cell(factorial(value))))
        actual = run('''
            #include <checked_math.y>
            ''' + PRINT_RESULT + '''
            void pow_check(int base,int exponent) {
                print_result(math::checked_power(base,exponent));
                int saved=4711;
                int ok=checked::power(base,exponent,&saved);
                println(f"{ok}:{saved}");
            }
            void fact_check(int number) {
                print_result(math::checked_factorial(number));
                int saved=4711;
                int ok=checked::factorial(number,&saved);
                println(f"{ok}:{saved}");
            }
            ''', checks)
        self.check_lines(actual, expected)

    def test_fixed_decimal_parse_and_format_preserve_scale_with_large_exponents(self):
        checks, expected = [], []
        cases = []
        random = seeded_random(157)
        for scale in (0, 1, 2, 8, 17, 18):
            for coefficient in (MIN, MIN + 1, -123456789, -1, 0, 1, 123456789, MAX - 1, MAX):
                cases.append((fixed(coefficient, scale), scale, coefficient))
                sign = "-" if coefficient < 0 else "+"
                exponent = -scale - 3
                cases.append((f" \t{sign}00{abs(coefficient)}000E{exponent:+d} ", scale, coefficient))
        for _ in range(22):
            scale = random.randrange(19)
            coefficient = random.randrange(MIN, MAX + 1)
            cases.append((fixed(coefficient, scale), scale, coefficient))
        cases.extend((spelling, scale, None) for spelling, scale in (
            (".", 0), ("+.", 0), ("-1e", 0), ("1e-", 0), ("1e9999999", 18), ("1e-9999999", 18),
            ("1e -1", 18), ("NaN", 0), ("1.00.0", 0), ("1\0", 0), ("12_3", 0), ("1.01", 1),
            ("9223372036854775808", 0), ("-9223372036854775809", 0), ("1", -1), ("1", 19),
            ("0" * 4097, 0),
        ))
        cases += [("-0e-999999999", 8, 0), ("0" * 4095 + "1", 0, 1), ("0123." + "0" * 4091, 0, 123)]
        for spelling, scale, coefficient in cases:
            checks.append(f"check({dumps(spelling)},{scale})?;")
            if coefficient is None:
                expected.append("error")
            else:
                expected.extend((str(coefficient), str(scale), fixed(coefficient, scale)))
        actual = run('''
            import std.decimal as decimal;
            result::Status check(text spelling,int scale) {
                auto number=decimal::parse(spelling,scale);
                if(!number.is_ok()) {
                    println("error");
                    return result::success();
                }
                auto value=number.value();
                using auto rendered=value.format()?;
                println(value.units());
                println(value.scale());
                println(rendered.view());
                return result::success();
            }
            ''', checks)
        self.check_lines(actual, expected)

    def test_range_matches_python_in_both_directions_including_extreme_steps(self):
        cases = [
            (MIN, MAX, MAX), (MAX, MIN, MIN), (MIN, MAX, MAX - 1), (MAX, MIN, -MAX),
            (MIN, MIN + 9, 2), (MAX, MAX - 9, -2), (14, 14, 1), (2, 0, 1), (0, 2, -1),
        ]
        random = seeded_random(39012)
        for _ in range(56):
            first = random.randint(-120, 120)
            stop = first + random.randint(-40, 40)
            step = random.choice((-MAX, -11, -3, -1, 1, 2, 13, MAX))
            cases.append((first, stop, step))
        checks = [f"check({first},{stop},{step});" for first, stop, step in cases]
        expected = []
        for first, stop, step in cases:
            values = list(range(first, stop, step))
            expected += [str(len(values)), *map(str, values), str(len(values)), str(len(values))]
        actual = run('''
            void check(int first,int stop,int step) {
                auto values=range(first,stop,step);
                println(len(values));
                int times=0;
                for(auto index,auto value in values) {
                    if(index!=times) { println("invalid ordinal"); }
                    println(value);
                    times++;
                }
                println(times);
                times=0;
                for(auto value in values) { times++; }
                println(times);
            }
            ''', checks)
        self.check_lines(actual, expected)


if __name__ == "__main__":
    unittest.main()
