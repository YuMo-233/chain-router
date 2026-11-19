# -*- coding: utf-8 -*-
# 打开终端，运行：  python 测试模型.py
# 然后依次粘贴地址、密钥、模型名、你想说的话，回车即可。

import json
import urllib.request
import urllib.error

print("=== 测试一个模型能不能用 ===\n")

base = input("1. 地址（例如 http://127.0.0.1:18888）：").strip()
key = input("2. 密钥：").strip()
model = input("3. 模型名（例如 combo:df-ofm）：").strip()
msg = input("4. 你想让它回什么（直接回车＝随便聊一句）：").strip()
if not msg:
    msg = "用一句话介绍你自己"

base = base.strip().rstrip("/")
if not base.startswith("http"):
    base = "http://" + base
# 不管你有没有写 /v1 或 /v1/chat/completions，都自动纠正，避免变成 /v1/v1/...
for tail in ("/chat/completions", "/messages", "/v1"):
    if base.endswith(tail):
        base = base[: -len(tail)]
base = base.rstrip("/")

body = {
    "model": model,
    "messages": [{"role": "user", "content": msg}],
    "max_tokens": 2000,
}
req = urllib.request.Request(
    base + "/v1/chat/completions",
    data=json.dumps(body).encode("utf-8"),
    headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    method="POST",
)

def api_get(base, path):
    """读插件自己的管理接口（不需要密钥，只在本机能问）。"""
    try:
        with urllib.request.urlopen(base + path, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


print("\n发送中...\n")

def list_models(base, key):
    """读一下网关里实际有哪些模型，用来对照。"""
    try:
        r = urllib.request.Request(base + "/v1/models",
                                   headers={"Authorization": "Bearer " + key})
        with urllib.request.urlopen(r, timeout=30) as resp:
            return [m["id"] for m in json.loads(resp.read().decode("utf-8")).get("data", [])]
    except Exception:
        return None


try:
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.loads(r.read().decode("utf-8"))
    text = (data["choices"][0]["message"].get("content") or "").strip()
    print("================ 能用 ================")
    if text:
        print(text)
    else:
        print("（接口通了，但正文是空的。通常是这个模型把额度全用来思考了，"
              "换个模型或者不管它也行，不算坏。）")
    print("=====================================")
except urllib.error.HTTPError as e:
    detail = e.read().decode("utf-8", "ignore")
    print("================ 不能用 ==============")
    print("HTTP", e.code)
    print(detail[:600])
    print("-------------------------------------")
    if e.code == 404:
        print("→ 这个网关里没有这个模型名。诊断：")
        ids = list_models(base, key)
        if ids is None:
            print("   （连模型清单都读不到，地址可能不是那个转发网关）")
        else:
            combos = [i for i in ids if i.startswith("combo:")]
            print("   网关现有 %d 个模型，其中链路 %d 条。" % (len(ids), len(combos)))
            if combos:
                for c in combos[:10]:
                    print("      可用：" + c)
            else:
                pref = {}
                for i in ids:
                    k = i.split("/")[0] if "/" in i else "无前缀"
                    pref[k] = pref.get(k, 0) + 1
                top = sorted(pref.items(), key=lambda kv: -kv[1])[:6]
                print("      模型来源：" + "、".join("%s %d个" % (k, v) for k, v in top))
                print("      例：" + "，".join(ids[:5]))

            info = api_get(base, "/api/our-free-model/combos")
            if isinstance(info, dict) and isinstance(info.get("combos"), list):
                saved = info["combos"]
                usable = [u.get("name") for u in (info.get("usable") or [])]
                print("   配置里存了 %d 条链，当前可用 %d 条。" % (len(saved), len(usable)))
                for c in saved:
                    nm = c.get("name") or "?"
                    print("      %s（%d 个成员）→ %s"
                          % (nm, len(c.get("models") or []),
                             "可用" if nm in usable else "不可用"))
                if saved and not usable:
                    print("   ↑ 链配置在，但成员一个都不在模型清单里，所以整条被丢掉。")
                elif not saved:
                    print("   ↑ 服务端根本没存到链：没点保存，或者端口是另一个实例。")
    elif e.code == 401:
        print("→ 密钥错了。")
    elif e.code in (502, 504):
        print("→ 名字是对的，但模型本身失败了（限流/额度/地区限制）。")
    print("=====================================")
except Exception as e:
    print("================ 连不上 ==============")
    print(e)
    print("-------------------------------------")
    print("→ 检查地址和端口，以及那个转发开关开了没有。")
    print("=====================================")

input("\n按回车关掉...")
