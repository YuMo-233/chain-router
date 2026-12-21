# -*- coding: utf-8 -*-
"""控件契约测试：渲染出来的 data-* 属性必须真有处理器接得住。

背景（Item 512 修复）：「均衡负载」复选框渲染的是 data-balinput，change 处理器
查的却是 el.dataset.balininput（多拼了两个 in）。名字对不上 → 处理器永远不触发
→ 勾选没写进 S.cfg → 点保存提交旧值。整条链路静默失灵，页面上看不出来。

这份测试从 router/page.py 里抽两类东西做交叉断言：
  A. 渲染侧的 data-xxx 属性（HTML 字符串里的）
  B. 处理器侧的 el.dataset.xxx 读取（JS 里的）
任何一边有、另一边没有，都是「控件静默失灵」的坑，判红。

另外钉死三条硬契约：
  1. page.py 里不存在字符串 balininput（历史拼写错误不许回来）
  2. 「暴露给下游」「均衡负载」两个复选框都走通用 data-path 机制
  3. 通用处理器里「暴露给下游」的黄色警示条是数据驱动同步的（syncExpUI）

跑法：python -I -X utf8 tests/测试_控件契约.py
"""
import io
import os
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

fails = []


def check(label, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + label + (("  " + str(extra)) if extra else ""), flush=True)
    if not cond:
        fails.append(label)


def camel_to_attr(key):
    """dataset 键还原成 data- 属性名：mhistsize→data-mhistsize，provName→data-prov-name。"""
    return "data-" + re.sub(r"(?<!^)(?=[A-Z])", "-", key).lower()


with open(os.path.join(ROOT, "router", "page.py"), encoding="utf-8") as fh:
    src = fh.read()

# ============================================================
# 一、历史拼写错误钉死不许回来
# ============================================================
check("page.py 里不存在字符串 balininput（当年的拼写错误）", "balininput" not in src)

# ============================================================
# 二、两个开关都走通用 data-path（和「组嘱咐启用」「只给这一组的嘱咐」同一套）
# ============================================================
def swrow_input(marker, span=800):
    """找到某个 swrow 标记，返回它后面第一个 input 标签（找不到返回 None）。"""
    i = src.find(marker)
    if i < 0:
        return None
    j = src.find("<input", i)
    if j < 0 or j - i > span:
        return None
    k = src.find(">", j)
    return src[j:k + 1] if k >= 0 else None


exp_tag = swrow_input("data-expswrow")
bal_tag = swrow_input("data-balswrow")
check("找到「暴露给下游」开关行", exp_tag is not None)
check("找到「均衡负载」开关行", bal_tag is not None)
def has_config_path(tag, leaf):
    """复选框要么直接写 data-path，要么用 P(...) 生成 data-path（和「组嘱咐启用」同款）。"""
    if not tag:
        return False
    if "data-path=" in tag:
        return leaf in tag
    return ('P("system_inject_by_chain",g,"' + leaf + '")') in tag


check("「暴露给下游」复选框带 data-path 指向 system_inject_by_chain.expose",
      has_config_path(exp_tag, "expose"), exp_tag)
check("「均衡负载」复选框带 data-path 指向 system_inject_by_chain.balance",
      has_config_path(bal_tag, "balance"), bal_tag)
check("两个开关都不再挂自定义 data-expinput / data-balinput",
      bool(exp_tag) and bool(bal_tag)
      and "data-expinput" not in exp_tag and "data-balinput" not in bal_tag
      and "data-expinput" not in src and "data-balinput" not in src)

# ============================================================
# 三、自定义处理器分支已删干净（消除「处理器名拼错→控件静默失灵」这类坑）
# ============================================================
check("change 处理器里没有 expinput 自定义分支", "dataset.expinput" not in src)
check("change 处理器里没有 balinput 自定义分支", "dataset.balinput" not in src)

# ============================================================
# 四、通用处理器必须接得住复选框，且「暴露给下游」的警示条是数据驱动
# ============================================================
check("通用处理器按 el.checked 写复选框值",
      'var v = el.type==="checkbox" ? el.checked : el.value;' in src)
check("通用处理器里 expose 开关数据驱动同步 syncExpUI（黄色警示条/状态胶囊）",
      'path[0]==="system_inject_by_chain"' in src
      and 'path[path.length-1]==="expose"' in src
      and "syncExpUI(path[1])" in src)

# ============================================================
# 五、读取口径不许变：exposeOf 缺键按 true，balanceOf 缺键按 false
# ============================================================
m = re.search(r"function exposeOf\(g\)\{.*?\n\}", src, re.S)
check("exposeOf 定义还在", m is not None)
check("exposeOf 缺键按 true（和后端 group_exposed 一致）",
      m is not None and '!("expose" in gi)) return true;' in m.group(0))
m = re.search(r"function balanceOf\(g\)\{.*?\n\}", src, re.S)
check("balanceOf 定义还在", m is not None)
check("balanceOf 缺键按 false（和后端 group_balance 一致）",
      m is not None and '!("balance" in gi)) return false;' in m.group(0))

# ============================================================
# 六、通用契约 A：处理器读的每个 dataset.xxx，渲染侧（或代码里）必须有对应 data- 属性
# ============================================================
# 单遍扫描分类：dataset.foo 后面（可选地）紧跟单个 = 的是写入，其余是读取。
# 不能拆成两条正则：===/== 会让贪婪匹配回溯出残缺键名（sortable=== 截成 sortabl 这类假阳性）
reads, writes = set(), set()
for _m in re.finditer(r"\.dataset\.([A-Za-z0-9_]+)(\s*=(?!=))?", src):
    (writes if _m.group(2) else reads).add(_m.group(1))
orphan_reads = []
for key in sorted(reads):
    attr = camel_to_attr(key)
    if attr not in src and key not in writes:
        orphan_reads.append(key + "（找 " + attr + " 找不到）")
check("每个 dataset.xxx 读取都有对应的 data- 属性（或代码内赋值）",
      not orphan_reads, orphan_reads)

# ============================================================
# 七、通用契约 B：交互控件（input/select/textarea）身上的每个 data-* 属性都有处理器接
# ============================================================
# 接得住的标准：标签带 data-path（通用处理器兜底），或该属性在 JS 里有
# dataset.xxx 读取 / hasAttribute("data-xxx") / "[data-xxx]" 选择器接住
tags = re.findall(r"<(?:input|select|textarea)\b[^>]*>", src)
orphans = []
for tag in tags:
    attrs = set(re.findall(r"data-([a-z0-9_-]+)", tag))
    if not attrs:
        continue
    if "path" in attrs:  # 通用处理器按 data-path 接，整标签都有人管
        continue
    for a in sorted(attrs):
        camel = re.sub(r"-([a-z0-9])", lambda mm: mm.group(1).upper(), a)
        attr = "data-" + a
        handled = (camel in reads
                   or ('hasAttribute("' + attr + '")' in src)
                   or ("[" + attr + "]" in src))
        if not handled:
            orphans.append(a + "（@ " + tag[:60] + "…）")
check("交互控件上的 data-* 属性都有 dataset 处理器接住", not orphans, orphans)

# ============================================================
# 八、思考打转防范（Item 518）：设置页两控件 + 进行中切断按钮钉死拼写
# ============================================================
check("设置页有 loop_guard 开关（走通用 data-path 机制）", 'P("loop_guard")' in src)
check("设置页有 loop_repeat_threshold 数值行（row() 通用机制）",
      '"loop_repeat_threshold"' in src and "row(\"重复阈值\"" in src)
check("进行中行有 livecut 切断按钮（带 data-lid）",
      'data-act="livecut"' in src and "data-lid=" in src)
check("livecut 有处理器分支，且有防重复点的 dataset.lidcut",
      'act==="livecut"' in src and "dataset.lidcut" in src)

print()
if fails:
    print("FAILED " + str(len(fails)) + " 项：", flush=True)
    for x in fails:
        print("  - " + x, flush=True)
    sys.exit(1)
print("全部通过", flush=True)