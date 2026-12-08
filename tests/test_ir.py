"""Regressions for direct and indirect control flow in the optimizer."""

import unittest

from src.frontend.float_literals import float_literal_bits
from src.ir import HOST_SERVICES, I64_MAX, I64_MIN, IRError, format_native_cpp_features, parse_ir, read_native_cpp_features
from src.native import emit_c
from src.frontend.postprocessor import Postprocesser
from src.vm.runner import ExecutionError, Runner


class IntegerSyntaxTests(unittest.TestCase):
    def test_cpp_requirements_survive_ir_comments_and_validate_their_values(self):
        supported = {"std::span", "std::u8string", "char8_t", "std::expected"}
        header = format_native_cpp_features(supported)
        self.assertEqual(read_native_cpp_features(header), supported)
        self.assertEqual(read_native_cpp_features(header + header), supported)
        self.assertEqual(read_native_cpp_features("OUTNUM 3\n"), set())
        parse_ir(header + "OUTNUM 3\n")
        for comment in ("// y-native-cpp-feature", "// y-native-cpp-feature bogus",
                        "// y-native-cpp-feature char8_t extra"):
            with self.subTest(comment=comment), self.assertRaisesRegex(IRError, "invalid C\\+\\+ feature metadata"):
                read_native_cpp_features(comment)

    def test_float_bit_literals_round_once_to_the_destination_width(self):
        cases = (
            ("f32bits(1.000000059604644775390625)", 0x3f800000),
            ("f32bits(1.000000059604644775390626)", 0x3f800001),
            ("f32bits(1e-45)", 1),
            ("f32bits(-1e-100)", 0x80000000),
            ("f64bits(5e-324)", 1),
            ("f64bits(-0.0)", I64_MIN),
        )
        for literal, bits in cases:
            with self.subTest(literal=literal):
                self.assertEqual(float_literal_bits(literal), bits)
        with self.assertRaisesRegex(ValueError, "f32 bit literal overflows"):
            float_literal_bits("f32bits(3.5e38)")

    def test_system_service_ids_require_known_immediates(self):
        for instruction in ("SYS 0", "SYS -1", "SYS EAX"):
            with self.subTest(instruction=instruction):
                with self.assertRaisesRegex(IRError, "supported immediate service number"):
                    parse_ir(instruction)

    def test_named_host_services_also_decode_legacy_ir(self):
        for number, (name, _) in HOST_SERVICES.items():
            with self.subTest(service=name):
                instruction = [("HOST", (number,))]
                self.assertEqual(parse_ir(f"HOST {name}"), instruction)
                self.assertEqual(parse_ir(f"SYS {number}"), instruction)
        self.assertEqual(Postprocesser().process("SYS +024\nEXIT EAX\n"),
                         "HOST is_terminal\nEXIT EAX\n")
        self.assertEqual(emit_c("HOST is_terminal\nEXIT EAX\n"),
                         emit_c("SYS 24\nEXIT EAX\n"))
        with self.assertRaisesRegex(IRError, "unknown host service 'missing'"):
            parse_ir("HOST missing")

    def test_address_of_requires_a_cell(self):
        with self.assertRaisesRegex(IRError, "ADDR requires an address operand"):
            parse_ir("ADDR EAX 12")
        self.assertEqual(Runner(verbose=False).RUN("ADDR EAX %3\nEXIT EAX\n"), 3)

    def test_leading_zeros_do_not_change_integer_range(self):
        zeros = "0" * 5000
        instructions = parse_ir(
            f"OUTNUM +{zeros}{I64_MAX}\nOUTNUM -{zeros}{-I64_MIN}\n"
            f"MOV %{zeros}2:1 0\n"
        )
        self.assertEqual(instructions[:2], [("OUTNUM", (I64_MAX,)), ("OUTNUM", (I64_MIN,))])
        self.assertEqual(instructions[2][1][0].fixed, 3)

    def test_out_of_range_operands_use_ir_diagnostics(self):
        for token in ("9" * 5000, "-" + "0" * 5000 + str(-I64_MIN + 1)):
            with self.subTest(prefix=token[:8]):
                with self.assertRaisesRegex(IRError, "outside the signed 64-bit range") as error:
                    parse_ir(f"// header\n  OUTNUM {token}\n")
                self.assertEqual((error.exception.line, error.exception.column), (2, 10))
                self.assertLess(len(error.exception.detail), 120)


class ControlFlowTests(unittest.TestCase):
    def test_compact_source_ir_remaps_calls_locations_and_debug_ranges(self):
        raw = (
            "FRAME\nJMP @entry\n"
            "ALLOC @dead\nJMP 3\nMOV EAX 99\nRET\n"
            "LABEL @entry // yc-source 10\nCALL @apply // yc-source 20\nEXIT EAX\n"
            "ALLOC @apply\nJMP 3\n"
            "MOV EAX 42 // yc-source 30 // yc-block-start 1\nRET // yc-block-end 1\n"
        )
        symbols = {}
        locations = {}
        blocks = {}
        parsed = []
        compact = Postprocesser().process(raw, compact_ir=True, symbols=symbols, parsed=parsed,
                                          source_offsets=locations, block_ranges=blocks)
        self.assertEqual(compact, "FRAME\nJMP 1\nNOP\nCALL 2\nEXIT EAX\nMOV EAX 42\nRET\n")
        self.assertEqual(symbols, {"apply": (5, 7)})
        self.assertEqual(locations, {2: 10, 3: 20, 5: 30})
        self.assertEqual(blocks, {1: (5, 7)})
        self.assertEqual(parsed, parse_ir(compact))
        self.assertEqual(Runner(verbose=False).RUN(compact), 42)

    def test_compact_source_ir_preserves_program_counter_reads_and_dynamic_targets(self):
        for raw in (
            "JMP 2\nNOP\nMOV EAX EIP\nEXIT EAX\n",
            "JMP 2\nNOP\nMOV EAX 4\nCALLI EAX\nEXIT 0\n",
            "JMP 2\nNOP\nMOV EAX 4 // yc-unsafe\nEXIT EAX\n",
            "JMP 2\nNOP\nMOV EAX @entry\nEXIT EAX\nLABEL @entry\nEXIT 0\n",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(Postprocesser().process(raw, compact_ir=True), Postprocesser().process(raw))

    def test_vm_instruction_budget_counts_actual_steps(self):
        runner = Runner(verbose=False, max_steps=5)
        with self.assertRaisesRegex(ExecutionError, r"IR instruction 1: instruction limit \(5\) reached"):
            runner.RUN("NOP\nJMP -1\n")
        self.assertEqual(runner.total_instructions, 5)
        self.assertEqual(runner.RUN("NOP\nNOP\nNOP\nNOP\nEXIT 37\n"), 37)
        self.assertIsNone(Runner(verbose=False, max_steps=0).RUN(""))
        with self.assertRaisesRegex(ExecutionError, "IR instruction 0: instruction limit"):
            Runner(verbose=False, max_steps=0).RUN("EXIT 0")
        with self.assertRaisesRegex(ValueError, "nonnegative"):
            Runner(verbose=False, max_steps=-1)

    def test_fold_preserves_branch_entries_and_overflow(self):
        fold = Postprocesser().constant_fold
        self.assertEqual(fold("MOV EAX 2\nADD EAX 3\n"), "MOV EAX 5\nNOP\n")
        for ir in (
            "JMP 2\nMOV EAX 2\nADD EAX 3\n",
            "MOV EIP 2\nMOV EAX 2\nADD EAX 3\n",
            "MOV EBX 2\nJMP EBX\nMOV EAX 2\nADD EAX 3\n",
            "MOV EAX 9223372036854775807\nADD EAX 1\n",
        ):
            with self.subTest(ir=ir):
                self.assertEqual(fold(ir), ir)

    def test_dispatch_only_for_dynamic_entries(self):
        source = emit_c("MOV EIP 2\nEXIT 9\nMOV EAX 0\nEXIT EAX\n")
        self.assertIn("goto y_2;", source)
        self.assertNotIn("switch (y_next)", source)
        for ir in ("MOV EIP EAX\n", "MOV EBP 1\nMOV $0 1\n", "SEA EAX 0\n", "JMP EAX\n"):
            with self.subTest(ir=ir):
                self.assertIn("switch (y_next)", emit_c(ir))

    def test_parsed_ir_matches_folded_text_and_survives_native_lowering(self):
        raw = "MOV %0 2\nADD %0 3\nOUTNUM %0\nNOP\n"
        instructions = []
        text = Postprocesser().process(raw, parsed=instructions)
        self.assertEqual(text, "MOV %0 5\nNOP\nOUTNUM %0\nNOP\n")
        expected = parse_ir(text)
        self.assertEqual(instructions, expected)
        self.assertEqual(emit_c(text, instructions=instructions), emit_c(text))
        self.assertEqual(instructions, expected)

    def test_native_omits_unreachable_static_blocks_and_preserves_ir_indices(self):
        source = emit_c("JMP 3\nSYS 22\nOUT 88\nOUTNUM EIP\nEXIT 0\nOUT 89\n")
        self.assertNotIn("y_args_init(", source)
        self.assertNotIn("INT64_C(88)", source)
        self.assertNotIn("INT64_C(89)", source)
        self.assertIn("goto y_3;", source)
        self.assertIn("y_pc = 3;", source)
        conditional = emit_c("JPIF 2\nOUT 65\nEXIT 0\n")
        self.assertIn("INT64_C(65)", conditional)
        indirect = emit_c("MOV EAX 2\nJMP EAX\nOUT 88\nEXIT 0\n")
        self.assertIn("case 2:", indirect)
        self.assertIn("INT64_C(88)", indirect)

    def test_terminal_service_uses_only_the_base_runtime(self):
        source = emit_c("SYS 24\nEXIT EAX\n")
        self.assertIn("y_terminal_call(y_mem)", source)
        self.assertNotIn("y_system_call(", source)

    def test_known_pc_arithmetic_and_self_relative_jumps_do_not_dispatch(self):
        source = emit_c("NOP\nJMP EIP\nADD EIP 1\nOUT 88\nSUB EIP 0\nOUTNUM EIP\n")
        self.assertNotIn("switch (y_next)", source)
        self.assertIn("goto y_4;", source)
        self.assertNotIn("y_pc = 1;", source)
        self.assertNotIn("y_pc = 4;", source)
        self.assertIn("y_mem[Y_EIP] = y_pc;", source)
        self.assertIn("switch (y_next)", emit_c("ADD EIP EAX\nOUTNUM EIP\n"))

    def test_fixed_frame_slots_reduce_dispatch_when_ebp_stays_zero(self):
        source = emit_c("MOV $0 1\nADD $0 2\nOUTNUM $0\n")
        self.assertNotIn("switch (y_next)", source)
        self.assertIn("cell = &y_mem[INT64_C(0)];", source)
        self.assertIn("switch (y_next)", emit_c("MOV $0:-3 -5\nMOV $0 3\nOUT 65\nOUT 66\n"))

    def test_emits_program_counter_only_for_possible_reads(self):
        source = emit_c("MOV EAX 1\nADD %1 EAX\nOUTNUM %1\nOUTNUM EIP\n")
        self.assertEqual(source.count("y_mem[Y_EIP] = y_pc;"), 1)
        self.assertIn("cell = &y_mem[INT64_C(1)];", source)
        self.assertIn("y_mem[Y_EIP] = y_pc;", emit_c("OUTNUM %0:$0\n"))

    def test_emits_pc_updates_for_faults_and_observable_reads(self):
        source = emit_c("MOV EAX 1\nRF\nADD EAX 2\nOUTNUM EIP\nEXIT 0\n")
        self.assertNotIn("y_pc = 1;", source)
        self.assertIn("y_pc = 2;", source)
        self.assertIn("y_pc = 3;", source)
        self.assertNotIn("y_pc = 4;", source)

    def test_empty_instructions_share_code_at_original_indices(self):
        source = emit_c("JMP EAX\nNOP\nNOP\nOUTNUM EIP\nNOP\n")
        self.assertIn("case 1:\n    case 2:\n    case 3:\n        y_pc = 3;", source)
        self.assertNotIn("case 4:", source)
        self.assertNotIn("y_pc = 1;", source)
        self.assertNotIn("switch", emit_c("NOP\nNOP\n"))

    def test_numeric_struct_operand_is_not_a_function_marker(self):
        ir = "MOV $0 3\nMOV %3 1\nJMP @0\nEXIT 7\n"
        self.assertEqual(Runner(verbose=False).RUN(Postprocesser().process(ir)), 7)


if __name__ == "__main__":
    unittest.main()
