#此数据结构用于记录各个token的属性
from enum import Enum
from dataclasses import dataclass, field
from typing import List, Optional, Any

NUMERIC_TYPES = frozenset(("int", "double", "real"))
SCALAR_TYPES = NUMERIC_TYPES | {"bool", "text"}
REFERENCE_RULES = ("$REF_TYPE$", "$CONST_REF_TYPE$")

# ============ AST 节点 dataclass ============
@dataclass(frozen=True, slots=True)
class SyntaxMatch:
    """How the recognizer produced a node during a parse report."""

    kind: str
    rule: str
    component: str | None = None
    line: int | None = None
    alternative: int | None = None
    expansion: int | None = None


@dataclass(slots=True)
class ASTNode:
    """语法树节点，替代原始 tuple 以提高可读性和类型安全"""
    name: str           # 非终结符名（如 "ADD", "DIM", "IF" 等）
    rule: str           # 匹配的规则字符串
    oplist: list        # 操作数列表
    children: list      # 子节点编译后的代码列表
    source: str         # 源文本片段
    offset: int | None = None
    packed_variadic: bool = False
    syntax_match: SyntaxMatch | None = field(default=None, repr=False, compare=False)

    def __getitem__(self, index):
        """兼容旧 tuple 访问方式 node[0]..node[4]"""
        return (self.name, self.rule, self.oplist, self.children, self.source)[index]

    def __iter__(self):
        """兼容旧 tuple 的迭代"""
        return iter((self.name, self.rule, self.oplist, self.children, self.source))


class y_code():
    def __init__(self):
        self.return_num=0
        self.return_type=None
        self.text=""
        self.cannot_use_regs=set()
        pass
    def concat(self,code):
        pass
token_and_area_id=0
class token_type(Enum):
    function=1
    variable=2
    structure=3
class y_token:
    def __init__(self,kind=token_type.function,name="",size=0):
        global token_and_area_id
        token_and_area_id+=1
        self.id=token_and_area_id
        self.kind=kind          # 符号种类：function / variable / structure
        self.type=None          # 值类型（字符串，如 "int"/"double"/自定义结构名）
        self.name=name
        self.size=size
        self.functions=[]
        self.vars=[]
        self.field_initializer = None
        self.private_owner = None
        self.function_target = None
        
    def set_as_function(self,return_types,name,paras=[]):
        self.kind=token_type.function
        self.paras=paras
        self.name=name
        self.return_types=return_types
        self.type=return_types  # 兼容：函数的"值类型"=返回类型
    def set_as_variable(self,name,size,type,start_pos,muti_dimension=[]):
        self.kind=token_type.variable
        self.name=name
        self.size=size #记住这里是总大小
        self.type=type  # 值类型，例如 "int"
        self.start_pos=start_pos
        self.muti_dimension=muti_dimension
        self.is_param_array=False  # 是否为函数参数中的数组（指针语义）
        self.is_param_ref=False
        self.is_fixed_array_parameter = False
        self.is_slice = False
        self.readonly = False
        self.managed_resource = False
        self.borrow_origins = frozenset()

    @property
    def has_known_array_length(self):
        return not self.is_param_array or self.is_fixed_array_parameter

    def set_as_structure(self,name,size,functions=[],vars=[]):  
        self.kind=token_type.structure
        self.size=size
        self.name=name
        self.type=name  # 结构体的"值类型"就是它自己的名字
        self.functions=functions
        self.vars=vars
    def get_type(self):
        return self.type
    @staticmethod
    def trans_token(token):
        infos=token.split("[")
        ans=[]
        for i in infos:
            ans.append(i.replace(']', ''))
        return ans
    @staticmethod
    def trans_var(var):
        tokens=var.split(".")
        ans=[]
        for i in tokens:
            ans.append(y_token.trans_token(i))
        return ans
    def __str__(self):
        ans=f'ID:{self.id},token名:{self.name},种类:{self.kind}'
        if(self.kind==token_type.structure):
            ans+=f'拥有函数:{self.functions},拥有变量:{self.vars}'
            pass
        elif(self.kind==token_type.variable):
            ans+=f',值类型:{self.type},大小:{self.size},起始位置:{getattr(self,"start_pos","?")},维度{getattr(self,"muti_dimension",[])}'
            pass
        elif(self.kind==token_type.function):
            ans+=f'返回类型:{self.return_types},参数类型:{getattr(self,"paras",[])}'
        else:
            pass
        return ans
    def __repr__(self):
        return self.__str__()
SCALAR_LAYOUTS = {name: y_token(token_type.structure, name, 1) for name in SCALAR_TYPES}


class varea:#用于实现 函数 变量和 结构体的 作用域 oplist仍然需要用于操作数 每当有一个{}就需要实现一个添加一个新的作用域
    def __init__(self,father,is_top_area=True,name=" ",level=1): 
        global token_and_area_id
        token_and_area_id+=1
        self.id=token_and_area_id#用于标识唯一id
        self.father=father
        self.lookup_parent=father
        self.name=name
        self.is_top_area=is_top_area
        self.namespace = name.partition("<")[0].rpartition("::")[0] or (father.namespace if father is not None else "")
        self.is_structure = False
        self.readonly_receiver = father is not None and father.readonly_receiver
        self.export_block_aliases = father is None or father.export_block_aliases
        self.structure_layout = None
        self.field_initializers = []
        self.current_pos=0
        self.temporary_end = 0
        self.text_scope_slots = []
        self.parameter_end = 0
        self.aggregate_return_slot = None
        self.default_argument_flags = None
        self.areas=[]
        self.vars=[]
        self._tokens_by_name = {}
        self._block_aliases = {}
        self.binding_revision = 0
        self.level=level
    def new_area(self,is_top_area,name=""):
        if not hasattr(self,"areas"):
            self.areas=[]
        area=varea(self,is_top_area,name,self.level+1)
        self.areas.append(area)
        return area
    def append_area(self,area):
        self.areas.append(area)
    def add_current_pos(self,size):
        self.current_pos+=size
    def _bind_first(self, bindings, token):
        if token.name not in bindings:
            self.binding_revision += 1
            bindings[token.name] = (token, self.binding_revision)

    def append_var(self,var,size=0, *, export_block_alias=True): #有的是类型，有的是函数,只有变量才需要size  注意到类型不需要大小！
        self.vars.append(var)
        self._bind_first(self._tokens_by_name, var)
        frame = self.find_top_father()
        var.frame_area = frame
        var.declaration_scope = self
        if frame is not self and export_block_alias and self.export_block_aliases:
            # Keep names available to older source that uses a declaration after its block.
            frame._bind_first(frame._block_aliases, var)
        frame.add_current_pos(size),
    def find_top_father(self):
        if(self.is_top_area) :return self
        else: return self.father.find_top_father()
    def clac_current_pos(self):
        return self.find_top_father().current_pos
    def __str__(self):
        ans=" "*self.level+f',ID:{self.id},层级:{self.level},顶级域:{self.is_top_area},区域名{self.name},token数:{len(self.vars)},区域数:{len(self.areas)}\n'
        if self.vars!=[]:
            ans+=" "*self.level+"--展示变量中--\n"
            for i in self.vars:
                ans+=" "*(self.level+1)+str(i)+"\n"
        if self.areas!=[]:
            ans+=" "*self.level+"--展示区域中--\n"
            for i in self.areas:
                ans+=" "*self.level+str(i)
        return ans
    def __repr__(self):
        return self.__str__()
    def find_area(self,area_name):
        """沿父链向上搜索指定名称的作用域"""
        current = self
        while current is not None:
            if current.name == area_name:
                return current
            current = current.father
        return None

    def local_token(self, name, revision=None, *, namespace=""):
        if self.father is None and "::" not in name:
            while namespace:
                token = self.local_token(f"{namespace}::{name}", revision)
                if token is not None:
                    return token
                namespace = namespace.rpartition("::")[0]
        entry = self._tokens_by_name.get(name)
        if entry is not None and (revision is None or entry[1] <= revision):
            return entry[0]
        entry = self._block_aliases.get(name)
        if entry is not None and (revision is None or entry[1] <= revision):
            return entry[0]
        return None

    def block_aliases(self):
        return (token for token, _ in self._block_aliases.values())

    def find_token(self,name):
        """沿父链向上逐层搜索变量（链式作用域查找）"""
        current = self
        while current is not None:
            token = current.local_token(name, namespace=self.namespace)
            if token is None and current.structure_layout is not None:
                if name in (current.name, current.name.rpartition("::")[2]):
                    token = current.structure_layout
            if token is not None:
                return token
            current = current.lookup_parent
        return None

    def find_type(self, name):
        return SCALAR_LAYOUTS.get(name) or self.find_token(name)


def class_owner(area):
    if hasattr(area, "receiver"):
        return area.receiver
    while area is not None and not area.is_structure:
        area = area.lookup_parent
    return None if area is None else area.name


def readonly_variable(name, token, area):
    if getattr(token, "readonly", False):
        return True
    if not area.readonly_receiver:
        return False
    if token is None:
        return name == "this"
    frame = getattr(token, "frame_area", None)
    return frame is not None and frame.is_structure and frame.name == class_owner(area)


def test(area_tree):
    sub_area=area_tree.new_area(True) #添加子节点
    area_tree=sub_area #使得子节点成为当前节点
if __name__=="__main__":
    a=varea(None)
    print(a)
    test(a)
    print(a)
    
    
    # b=varea(a)
    # a.append_area(b)
    # a.append_var(y_token(token_type.variable))
    # print(a)
    # print(y_token.trans_var("a[10][c].b[i][j]"))
