// Shared by the classroom and standalone parse-tree reports. Read only parser evidence.
const treeRoles = {
    SENTENCE: "语句", DIM: "声明", LET: "只读绑定", TYPE: "类型", TOKEN: "名字", EMPTY: "词之间的分隔",
    VAR: "变量或成员", CONST: "整数常量", REAL_LITERAL: "实数常量", BOOLEAN_LITERAL: "布尔常量",
    STRING: "字符串", UTF8_LITERAL: "UTF-8 文本", BYTE_LITERAL: "字节串", INTERPOLATED_TEXT: "插值文本",
    VALUE: "值表达式", OP: "表达式", OPN: "操作数", FACTOR: "因子", UNARY: "一元表达式",
    ADD: "加法或拼接", SUB: "减法", MUL: "乘法", DIV: "除法", MOD: "取余", NEG: "取负",
    NOT: "取反", AND: "按位与", OR: "按位或", XOR: "按位异或", JUDGE: "比较", EQUAL: "赋值",
    INCR: "自增", DECR: "自减", COND: "条件", COND_ATOM: "条件项", LOGICAL_AND: "逻辑与分组",
    IF: "条件分支", ELIF: "后续分支", GUARD: "前置条件", SWITCH: "多路分支", CASELIST: "分支列表",
    WHILE: "条件循环", FOR: "遍历或计数循环", DO: "后判断循环", BREAK: "退出", CONTINUE: "跳到下一轮",
    AREA: "代码块", AREA_S: "代码块开始", AREA_E: "代码块结束", FUNC: "函数定义", FUNCNAME: "函数或类型名",
    CALL: "调用", PAR: "形参列表", tPAR: "形参项", ARG: "实参列表", tARG: "实参项", RETURN: "返回",
    RETURN_WORD: "返回关键字", OUTNUM: "数值输出", PRINT: "输出", IN: "字符输入", NAMED_ARGUMENT: "命名实参",
    VARIADIC_PARAMETER: "可变参数", REF_TYPE: "引用类型", CONST_REF_TYPE: "只读引用类型",
    STRUCTURE: "类型定义", SCOPED_NAME: "限定名", SCOPED_TOKEN: "限定标识符", FIELD_NAME: "字段名",
    TEMPLATE_FUNCTION: "泛型函数", TEMPLATE_SPEC: "泛型声明", TEMPLATE_PARAMETERS: "泛型形参列表",
    TEMPLATE_PARAMETER: "泛型形参", GENERIC_IDENTIFIER: "泛型标识符", GENERIC_OPEN: "左尖括号",
    GENERIC_CLOSE: "右尖括号", GENERIC_TYPE: "泛型类型", DEFER: "延迟执行", TRY_CATCH: "错误处理",
    TRY_RESULT: "结果传播", ARRAY_LITERAL: "数组字面量", ARRAY_ITEM: "数组元素", ARRAY_TAIL: "后续元素",
    ARRIDX: "下标访问", SUBSCRIPTS: "下标列表", COLLECTION_SLICE: "区间切片", TEXT_STRIDE: "带步长的文本切片",
    SLICE_FIRST: "切片起点", SLICE_LAST: "切片终点", LIST_COMPREHENSION: "列表推导",
    PARALLEL_ASSIGN: "平行赋值", PARALLEL_NAMES: "左侧名字", PARALLEL_VALUES: "右侧值", PARALLEL_TAIL: "后续值"
};

function explainTreeNode(data, id, read) {
    const node = data.nodes[id];
    const match = data.matches[node.match];
    const parent = data.nodes[node.parent];
    const children = node.groups.flat();
    const part = name => children.find(i => data.nodes[i].name === name);
    const quote = i => "「" + read(i).trim().replace(/\s+/g, " ") + "」";
    const role = treeRoles[node.name] || node.name;
    const precedence = m => m?.kind === "expression" && m.rule.match(/^(.*?) · precedence (\d+) · (left|right) associative/);
    const op = precedence(match);
    if (match?.kind === "implicit") return "解析器为了表示省略的部分补入了这个节点。源码里没有单独写出它。";
    if (op && children.length === 2) {
        const outer = precedence(data.matches[parent?.match]);
        let text = "把" + quote(children[0]) + "和" + quote(children[1]) + "分在运算符 " + op[1] + " 的两侧。";
        if (outer && Number(op[2]) > Number(outer[2])) {
            text += op[1] + " 的优先级 " + op[2] + " 高于外层 " + outer[1] + " 的 " + outer[2] + "，这一段先结合。";
        } else {
            text += "优先级为 " + op[2] + "，同级运算按" + (op[3] === "left" ? "从左到右" : "从右到左") + "结合。";
        }
        return text;
    }
    switch (node.name) {
        case "DIM": {
            const name = part("TOKEN"), type = part("TYPE");
            const value = children.find(i => ["VALUE", "ARRAY_LITERAL", "STRING", "LIST_COMPREHENSION"].includes(data.nodes[i].name));
            return (parent?.name === "tPAR" ? "此处分支把它识别为形参" : "这里声明了变量") +
                (name === undefined ? "" : quote(name)) + "。" +
                (value === undefined ? "" : "初始值来自" + quote(value) + "。") +
                (type !== undefined && read(type) === "auto" ? "auto 把具体类型留给语义分析阶段推导。" : "");
        }
        case "EQUAL": return "这是写入操作。先求右边的值，再按赋值符号更新左侧目标。判断是否相等要看比较节点 JUDGE。";
        case "JUDGE": return "比较两侧的表达式，得到条件的真假。沿着父节点向上看，就能找到使用这个条件的地方。";
        case "IF": return "先判断条件。成立时进入第一个代码块，否则检查后续分支。树里保留了所有写出的分支。";
        case "WHILE": return "先检查条件，成立才执行循环体。每轮结束后重新检查，所以循环体也可能一次都不执行。";
        case "FOR": return match?.rule.includes(";") ? "按初始化、条件、更新和循环体来读。执行时先进入循环体，再做更新，最后回到条件。"
            : "每轮从被遍历的值中取出一项，交给循环变量，再进入循环体。";
        case "FUNC": return "这里定义函数。形参规定它接收什么，代码块描述调用后要做什么。";
        case "CALL": return "这是一次调用。沿实参分支看传入的值，具体调用哪一个重载要等语义分析决定。";
        case "RETURN": return "执行到这里会离开当前函数。若有返回表达式，它的值会交给调用者。";
        case "TYPE": return read(id) === "auto" ? "auto 表示从初始化表达式推导类型，这棵树还未做类型推导。" : "这里写的是类型，限制相应的值可以怎样使用。";
        case "TOKEN": return "这是一个名字，含义由所在位置决定。沿父节点可以判断它用于声明、调用还是其他结构。";
        case "CONST": return "这里直接写出了一个整数。数值怎样参与计算，要看外层表达式。";
        case "VAR": return "这里通过名字引用一个值或存储位置。它对应哪一个变量由作用域决定。";
        case "EMPTY": return "这是分隔位置，常见于类型与名字之间。精简视图会隐藏它。";
        case "ARRAY_LITERAL": return "方括号包含按源码顺序排列的元素。第一个元素和逗号后的元素可能分属不同的子节点。";
        case "ARRIDX": return "先定位被访问的对象，再读取各维下标。解析成功不保证运行时下标一定合法。";
        case "COLLECTION_SLICE": return "切片从起点开始，到终点之前结束。沿子节点看哪些边界被显式写出。";
        case "OUTNUM": return "先求括号内表达式的值，再把数值写到输出。";
        case "PARALLEL_ASSIGN": return "先取出右侧各项的原值，再分别写入左侧目标，所以可以交换两个变量。";
        case "TRY_CATCH": return "第一个代码块处理正常路径，传播到这里的失败结果交给 catch 分支。";
        case "TRY_RESULT": return "问号表示检查结果，成功时取出其中的值，失败时沿错误路径传播。";
        case "DEFER": return "把这项操作延迟到退出当前作用域时执行。同一作用域内后登记的操作先执行。";
    }
    if (match?.kind === "selector") return "选择器解析器把一段连续的访问或切片归为一组。按顺序检查它的各个组成部分。";
    if (children.length === 1) return "这里把" + quote(children[0]) + "识别为" + role + "。下一层是" +
        (treeRoles[data.nodes[children[0]].name] || data.nodes[children[0]].name) + "。";
    if (children.length) return "这是" + role + "。它直接包含 " + children.length + " 个节点，按规则中的位置分组。";
    return "这是" + role + "的末端节点。匹配到的内容来自预处理后的文本。";
}

function matchOrigin(match) {
    if (!match) return "未记录匹配规则";
    if (match.kind === "grammar") return "grammar.txt 第 " + match.line + " 行 · 分支 " +
        match.alternative + " · 展开 " + match.expansion;
    return {expression: "表达式优先级解析器", selector: "选择器解析器", implicit: "解析器补入"}[match.kind] || match.kind;
}
