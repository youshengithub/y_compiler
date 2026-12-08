#!/usr/bin/env python3
"""
=== 端到端 .y 源代码测试 ===

运行方式：
  cd y_compiler
  python tests/test_e2e.py
"""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.artifacts import work_directory

TIMEOUT_SEC = 45
VM_MAX_STEPS = 10_000_000

TEST_CASES = [
    ("t01_assign_out.y",    "A",    False),
    ("t02_add.y",           "A",    False),
    ("t03_sub.y",           "A",    False),
    ("t04_mul.y",           "B",    False),
    ("t05_div.y",           "A",    False),
    ("t06_mod.y",           "1",    False),
    ("t07_and.y",           "8",    False),
    ("t08_or.y",            "A",    False),
    ("t09_xor.y",           "A",    False),
    ("t10_if_else_true.y",  "Y",    False),
    ("t11_if_else_false.y", "N",    False),
    ("t12_if_no_else.y",    "A",    False),
    ("t13_while.y",         "A",    False),
    ("t14_for.y",           "5",    False),
    ("t15_do_while.y",      "ABC",  False),
    ("t16_cmp_ops.y",       "YYY",  False),
    ("t17_nested_if.y",     "A",    False),
    ("t18_compound.y",      "Z",    False),
    ("t19_string.y",        "A",    False),
    ("t20_asm.y",           "A",    False),
    ("t21_func.y",          "A",    False),
    ("t22_define.y",        "A",    False),
    ("t23_nested_loop.y",   "9",    False),
    ("t24_multi_out.y",     "OK",   False),
    ("t25_sum.y",           "6",    False),
    ("t26_precedence_mul_add.y", "7", False),
    ("t27_precedence_mul_sub.y", "4", False),
    ("t28_precedence_paren.y",   "9", False),
    ("t29_precedence_div_add.y", "4", False),
    ("t30_precedence_mixed.y",   "8", False),
    ("t31_func_return.y",       "A",    False),
    ("t32_dim_init.y",          "A",    False),
    ("t33_dim_expr_init.y",     "A",    False),
    ("t34_compound_add.y",      "A",    False),
    ("t35_compound_sub.y",      "A",    False),
    ("t36_compound_mul.y",      "A",    False),
    ("t37_incr.y",              "A",    False),
    ("t38_decr.y",              "A",    False),
    ("t39_break.y",             "3",    False),
    ("t40_continue.y",          "2",    False),
    ("t41_outnum.y",            "65",   False),
    ("t42_multiline_comment.y", "A",    False),
    ("t43_struct.y",            "AB",   False),
    ("t44_while_break.y",       "1",    False),
    ("t45_func_multi_args.y",   "A",    False),
    ("t46_out_expr.y",          "A",    False),
    ("t47_for_incr.y",          ":",    False),
    ("t48_outnum_expr.y",       "100",  False),
    ("t49_compound_div_mod.y",  "6",    False),
    # — 新增功能测试 —
    ("t50_array_index.y",       "ABC",  False),
    ("t51_negative.y",          "A",    False),
    ("t52_void_call.y",         "A",    False),
    ("t53_global_var.y",        "A",    False),
    ("t54_recursive.y",         "0",    False),
    ("t55_switch.y",            "B",    False),
    ("t56_method.y",            "A",    False),
    ("t57_array_param.y",       "B",    False),
    ("t58_switch_case.y",       "C",    False),
    ("t59_fib.y",               "3",    False),
    ("t60_global_counter.y",    "3",    False),
    ("t61_array_sum.y",         "6",    False),
    ("t62_nested_func.y",       "A",    False),
    ("t63_expr_arg.y",          "A",    False),
    ("t64_multi_return.y",      "B",    False),
    ("t65_struct_calc.y",       "A",    False),
    ("t66_method_call.y",       "B",    False),
    ("t67_array_func.y",        "B",    False),
    ("t68_nested_struct.y",     "A",    False),
    ("t69_func_call_in_expr.y", "A",    False),
    ("t70_mutual_recursion.y",  "C",    False),
    # — 算法测试 —
    ("t71_while_sum.y",         "55",   False),
    ("t72_dowhile_count.y",     "1",    False),
    ("t73_nested_for.y",        "9",    False),
    ("t74_func_fib_iter.y",     "55",   False),
    ("t75_gcd.y",               "12",   False),
    ("t76_power.y",             "256",  False),
    ("t77_abs_val.y",           "42",   False),
    ("t78_array_reverse.y",     "CBA",  False),
    ("t79_bubble_sort.y",       "123",  False),
    ("t80_max_min.y",           "9",    False),
    # — 新增功能：switch/case、成员函数、继承 —
    ("t81_switch_case.y",       "B",    False),
    ("t82_switch_default.y",    "D",    False),
    ("t83_method.y",            "B",    False),
    ("t84_method_return.y",     "A",    False),
    ("t85_constructor.y",       "AB",   False),
    ("t86_inheritance.y",       "4",    False),
    ("t88_strlen.y",            "5",    False),
    ("t89_switch_no_default.y", "A",    False),
    ("t90_method_multi.y",      "D",    False),
    ("t91_multi_instance.y",    "AB",   False),
    ("t92_switch_fallthrough.y","AC",   False),
    ("t93_method_modify.y",     "A",    False),
    ("t94_nested_struct_access.y","A",  False),
    ("t95_struct_access.y",     "AB",   False),
    ("t96_linked_list.y",       "3",    False),
    ("t97_method_chain.y",      "C",    False),
    ("t98_switch_assign.y",     "B",    False),
    ("t99_method_loop.y",       "5",    False),
    ("t100_stack.y",            "CBA",  False),
    # — 综合测试：方法进阶 + switch进阶 —
    ("t101_method_if.y",        "Y",    False),
    ("t102_multi_instance_method.y","BD",False),
    ("t103_queue.y",            "AB",   False),
    ("t104_switch_func.y",      "C",    False),
    ("t105_state_machine.y",    "A",    False),
    # — 新增功能：else if / JUDGE表达式 / 逻辑运算 / 嵌套函数 / 数组表达式下标 / 表达式初始化 —
    ("t106_else_if.y",          "B",    False),
    ("t107_judge_expr.y",       "5",    False),
    ("t108_logic_and.y",        "A",    False),
    ("t109_logic_or.y",         "A",    False),
    ("t110_logic_not.y",        "A",    False),
    ("t111_nested_call.y",      "A",    False),
    ("t112_arr_expr_idx.y",     "CE",   False),
    ("t113_dim_expr_init.y",    "A",    False),
    ("t114_complex_judge.y",    "2",    False),
    ("t115_fib_nested_call.y",  "3",    False),

    # ---- 数组作为函数参数 ----
    ("t116_arr_param_read.y",   "D",    False),  # 数组参数读取
    ("t117_arr_param_write.y",  "B",    False),  # 数组参数写入
    ("t118_arr_param_pass.y",   "A",    False),  # 数组参数再传递
    ("t119_arr_param_sort.y",   "1",    False),  # 数组参数排序
    ("t120_global_arr_param.y", "C",    False),  # 全局数组参数

    # ---- 预处理器增强: 宏/条件编译/标准库 ----
    ("t121_func_macro.y",       "A",    False),  # 函数式宏
    ("t122_ifdef.y",            "AB",   False),  # #ifdef / #ifndef
    ("t123_undef.y",            "AB",   False),  # #undef
    ("t124_include_stdio.y",    "65",   False),  # stdio.y print_int
    ("t125_include_math.y",     "A",    False),  # math.y abs
    ("t126_max_min.y",          "AB",   False),  # math.y max/min
    ("t127_gcd_lib.y",          "4",    False),  # math.y gcd
    ("t128_include_stdlib.y",   "F",    False),  # stdlib.y 全包含
    ("t129_multiline_macro.y",  "Hi",   False),  # 多行宏
    ("t130_ifdef_else.y",       "A",    False),  # #ifdef #else
    ("t131_include_guard.y",    "A",    False),  # include 防重复
    ("t132_pow.y",              "@",    False),  # pow_int
    ("t133_isqrt.y",            "7",    False),  # isqrt
    # — 新功能测试 —
    ("t134_char_literal.y",     "A",    False),  # 字符字面量
    ("t135_char_literal_calc.y","C",    False),  # 字符字面量计算
    ("t136_enum_basic.y",       "B",    False),  # enum 枚举
    ("t137_enum_value.y",       "A",    False),  # enum 指定值
    ("t138_typedef.y",          "A",    False),  # typedef
    ("t139_const.y",            "A",    False),  # const
    ("t140_ternary.y",          ":",    False),  # 三元运算符 true (10+48=58=':')
    ("t141_ternary_false.y",    "8",    False),  # 三元运算符 false (8+48=56='8')
    ("t142_for_dim.y",          ":",    False),  # for中DIM (10+48=58=':')
    ("t143_chain_sub.y",        "5",    False),  # 连续减法 (5+48=53='5')
    ("t144_chain_sub_var.y",    "<",    False),  # 变量连续减法 (12+48=60='<')
    ("t145_const_fold.y",       "7",    False),  # 常量折叠 (7+48=55='7')
    ("t146_perf_counter.y",     ":",    False),  # 性能计数 (10+48=58=':')
    ("t147_slice_library.y", "1 1 3 -1 -1 4 3 -1 1 -8\n1 猫猫 0 -1 -1 猫猫\n0 94 1 3 -52 1 4 1.25 -1 0", False),
    ("t148_namespaces.y", "12 22 105 13 7 4 2.5 3.75 4.5", False),
    ("t149_generic_classes.y", "4 2.5 2.5 10 2.5", False),
    ("t150_generic_functions.y", "6 7 720 2.75 14", False),
    ("t151_namespace_variables.y", "5 6 80 100 3 3 42", False),
    ("t152_checked_math.y", "0 17 0 17 1 -9223372036854775808 0 -9223372036854775808 1 -5 "
     "1 -9223372036854775808 0 -9223372036854775808 1 2432902008176640000 1 6 1 18", False),
    ("t153_constructors.y", "123 13 10 7 10.5 9 4 12 8.5 8.5", False),
    ("t154_reference_aliases.y", "31 25 28 5 5 3", False),
    ("t155_member_visibility.y", "12 4.5 2", False),
    ("t156_booleans.y", "1 0 1 0 0 1 0 1 -3 1 0 1 0 1 1 2 0 1 0 9", False),
    ("t157_generic_inference.y", "2.5 3 5 2.75 8 42 15 12 8 1 13 17", False),
    ("t158_auto_parameters.y", "6.5 9 42 3 2 7", False),
    ("t159_readonly_slices.y", "11 15 10 2 2.5 1 0", False),
    ("t160_const_methods.y", "7.25 8.5", False),
    ("t161_constant_expressions.y", "8 11 10 30 -3 2 -9223372036854775808 0 B", False),
    ("t162_const_references.y", "3.75 2.25 18 1 7 8.5", False),
    ("t163_string_escapes.y", '{"path":"a\\\\b"}\nC:\\temp', False),
    ("t164_generic_constructors.y", "3 0 1.5 1.5 7.25 5 6.5", False),
    ("t165_generic_default_parameters.y", "2 7.75 9 10.25 4.75 7.5 0 1 7 7.5 3 0 6.75 1 1.25 0.625 7.25 4.5 2 2.5", False),
    ("t166_generic_methods.y", "11 5.75 14 2.75 7.5 8.25 5.75 2.5", False),
    ("t167_integer_template_parameters.y", "4 4.25 4 4.25 6 7 4 3 1 5 6 4", False),
    ("t168_indexed_array_loops.y", "6 7 10 50 99 1 5 0", False),
    ("t169_explicit_generic_methods.y", "4 3 4 3 2 3.25 3.5 3 8 5 4 9 10", False),
    ("t170_partial_generic_arguments.y", "5 6 4.25 3 2.75 4.25 7.5 6.5 3.5 7.25 4.75", False),
    ("t171_destructuring.y", "3.25 0 9 9 5.75 8.25 2 7.75 4", False),
    ("t172_type_aliases.y", "2.5 7 3 1 3.75 4.25 5.25 2.5 3.25", False),
    ("t173_contextual_generic_results.y", "2.25 2 4 4 6 2 2 0 7.5 2.5 4 2 2.25 7.5 5.5 3 5.5 3 5.5 6", False),
    ("t174_generic_defaults.y", "2.25 2 3 4 4 4.5 1.5 7 0 3.25 4.5 3 3", False),
    ("t175_generic_default_calls.y", "1.25 8 2.75 7 4.75 2", False),
    ("t176_unused_generic_defaults.y", "14 7 4.75 6 2.75 2", False),
    ("t177_inferred_function_values.y", "7 12 12 7 8 2.75 12 4.25 12 8 1.25 2.5", False),
    ("t178_inferred_callback_parameters.y", "8 3.5 14 4.5 10 7 1.5 12 2.5 9 123 7 3.5 33", False),
    ("t179_conditional_generic_branches.y", "9.25 9.25 9.25 1.5 4.25 4 1 4.5 4.5 3.5 6", False),
    ("t180_println_scalars.y", "42\nY\n你好\n1.25\n-2.5\ntrue\nfalse\n", False),
    ("t181_contextual_array_literals.y", "4.5 4.5 4.5 4 4.5 7 2.5 123456", False),
    ("t182_collections.y", "4.5 2.5 2 0 0\n苹果 0 1 -1 1 1", False),
    ("t184_contextual_overloads.y", "4.5 4.5 10 4.5 9 5", False),
    ("t185_collection_loops.y", "3 1 5 1.25 2.5 3.75 1 0 2", False),
    ("t186_checked_arithmetic_results.y", "42 9223372036854775807 -9223372036854775808 -42 -4 -1 -1 -1 -1 -2", False),
    ("t187_default_standard_modules.y", "12 0 1 2 2\n42\nfalse\n", False),
    ("t188_array_statistics.y", "6 9.25 1.25 8 0 0 0 1 0 0 1", False),
    ("t189_collection_factories.y", "梨 0 1 15 2 8 0 0 0", False),
    ("t190_text_collections.y", "2\n2\n葡萄\n葡萄\n香蕉\n0\nfalse\n编号\ntrue\nfalse\n缺失\ntrue\n0\n0\n编号\n6\n", False),
    ("t191_split_join.y", "5\n苹果 / 梨 /  / 桃 / \ntrue\n0\n1\n0\n-2\n甲乙\n3\ntrue\n", False),
    ("t192_text_list_iteration.y", "0\n甲\n2\n乙\n3\n尾\n新\n绿\n青\n青\n绿\n-7\n2\n长\n1\n-2\n局部\n", False),
    ("t193_list_comprehensions.y", "2\n1.5\n1\n4\n2\n20\n99\n0\n0\n梨/苹果\n2\n-9\nbad value\n2.5\n", False),
    ("t194_collection_syntax.y", "4\n9\nfound\n14\n9\n0\n5\n7\n3\n成都\n乙\n1 + 2 = 3 {合计}\n共 3 个\n2\n-1\ndictionary key was not found\n", False),
    ("t195_collection_values.y", "32\n1\n4\n6\n2\n9\n9/1.5\n8/2.5\n1/20\n2/30\n1\n1\n4\n5\n3.5\n5\n", False),
    ("t196_python_tools.y", "User(name=小林, score=8)\nsame fields\n2\n2\n10\n梨/桃\n6\n.txt\ntrue\n1\ntrue\n", False),
    ("t197_generators.y", "41\n42\n3\n1\n甲\n3\n8\nproducer failed\nconsumer failed\n3\n0\n50\n4\n", False),
    ("t198_text_record_list.y", "User(name=组3, score=10, group=组3)\nUser(name=周, score=9, group=西)\n"
     "User(name=组3, score=10, group=组3)\nUser(name=组3, score=11, group=组3)\n"
     "record list index is out of bounds\n组3\n第42项\n固定\n梨/4\n42\n林\n0\n编号3\n4\n桃\n", False),
    ("t199_dictionary_iteration.y", "2\n3.75\n2\n3.75\n1\n2\n1\n2\ntrue\n新鲜2\n2\n", False),
    ("t200_text_operators.y", "你好猫🐈!\n🐈\n好猫🐈\n🐈梨\n葡\n冬\n春夏\n你好猫🐈!\n0\n0\n"
     "你好猫🐈!\n你好猫🐈!?\n丙🐈乙🍐甲\n🍐🐈\n丙乙甲\n丙乙\n0\n1\n", False),
    ("t201_control_flow_returns.y", "1\ntrue\n42\n42\n8\n42\ntrue\n11\n-17\n", False),

    ("t202_result_chains.y", "closed\n-11\nfirst\n0\nclosed\n-12\nmiddle\n1\n145\nclosed\n3\n40\n42\n20\n🍐\n", False),
    ("t203_loop_destructuring.y", "14\n70\n1\n30\n1\n8\n9\n梨/4\n桃/5\n桃/93\n梨/91\n", False),
    ("t204_chained_array_slices.y", "40\n123\n30\n10\n30\n77\n4.25\n9\n🍐\n山\n0\n", False),
    ("t205_literal_control_escapes.y", "7\n8\n12\n11\n4\n7\n8\n12\n11\n7\n8\n12\n11\n", False),
    ("t206_contextual_overload_and_generic_constructor.y", "41\n23\n7\n5\n", False),
    ("t207_assertions.y", "4\n3\n", False),
]

def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Y source corpus through the command line.")
    parser.add_argument("--timeout", type=int, default=TIMEOUT_SEC, metavar="SECONDS",
                        help="compile and run time allowed for each source file")
    parser.add_argument("--compact-ir", action="store_true", help="exercise compact source IR")
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout requires a positive number of seconds")
    with work_directory("yc e2e ") as directory:
        return run_cases(Path(directory) / "program.ir", timeout=args.timeout, compact_ir=args.compact_ir)


def run_cases(ir_path, *, timeout=TIMEOUT_SEC, compact_ir=False):
    
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    print("=" * 60)
    print("  端到端 .y 源代码测试")
    print("=" * 60)
    compile_flags = ["--compact-ir"] if compact_ir else []

    for filename, expected, skip in TEST_CASES:
        filepath = ROOT / "tests" / "cases" / filename

        if skip:
            skipped += 1
            print(f"  ⏭️  {filename}: SKIP")
            continue
        
        if not filepath.is_file():
            failed += 1
            msg = f"  ❌ {filename}: 文件不存在"
            print(msg)
            errors.append(msg)
            continue

        try:
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROOT / "main.py"), str(filepath),
                 "-o", str(ir_path), "--max-steps", str(VM_MAX_STEPS), *compile_flags],
                cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, encoding="utf-8",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            failed += 1
            msg = f"  ❌ {filename}: 编译或执行超过 {timeout} 秒"
            print(msg)
            errors.append(msg)
            continue
        except Exception as e:
            failed += 1
            msg = f"  ❌ {filename}: 异常 - {e}"
            print(msg)
            errors.append(msg)
            continue

        if result.returncode:
            failed += 1
            msg = f"  ❌ {filename}: {result.stderr.strip()}"
            print(msg)
            errors.append(msg)
            continue

        output = result.stdout
        if output == expected:
            passed += 1
            print(f"  ✅ {filename}: '{output}' == '{expected}'")
        else:
            failed += 1
            msg = f"  ❌ {filename}: 期望 '{expected}', 实际 '{output}'"
            print(msg)
            errors.append(msg)

    print()
    print("=" * 60)
    total = passed + failed + skipped
    print(f"  总计: {total} | 通过: {passed} ✅ | 失败: {failed} ❌ | 跳过: {skipped} ⏭️")
    
    if errors:
        print()
        print("  失败详情:")
        for e in errors:
            print(f"    {e}")
    
    print()
    if failed == 0:
        print("  🎉 ALL E2E TESTS PASSED!")
    
    return int(failed != 0)


if __name__ == "__main__":
    sys.exit(main())
