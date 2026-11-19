#!/usr/bin/env python3
"""
OFM（Our Free Model）本地转发网关 · 快速自检脚本
不依赖第三方库，Python 3.7+ 直接跑。

用法：
    python check_ofm.py http://127.0.0.1:端口 你的KEY
    python check_ofm.py http://127.0.0.1:端口 你的KEY combo:df-ofm
    python check_ofm.py http://127.0.0.1:端口 你的KEY --anthropic combo:df-ofm

不指定模型时：自动从 /v1/models 里挑 combo: 开头的链路，最多测 5 条。
"""
import sys
import json
import time
import urllib.request
import urllib.error

TIMEOUT = 120


def req(url, key, body=None, anthropic=False, stream=False):
    headers = {"Content-Type": "application/json"}
    if anthropic:
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, headers=headers,
                               method="POST" if data else "GET")
    t0 = time.time()
    try:
        with urllib.request.urlopen(r, timeout=TIMEOUT) as resp:
            raw = resp.read()
            return resp.status, time.time() - t0, raw
    except urllib.error.HTTPError as e:
        return e.code, time.time() - t0, e.read()
    except Exception as e:
        return -1, time.time() - t0, str(e).encode()


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    base = sys.argv[1].rstrip("/")
    key = sys.argv[2]
    args = sys.argv[3:]
    anthropic = "--anthropic" in args
    models = [a for a in args if not a.startswith("--")]

    path = "/v1/messages" if anthropic else "/v1/chat/completions"

    # 1) 探活 + 拉清单
    status, dt, raw = req(base + "/v1/models", key)
    print("[1] GET /v1/models  ->  HTTP %s  %.2fs" % (status, dt))
    if status != 200:
        print("    ✗ 地址或密钥不对。返回：" + raw[:200].decode("utf-8", "ignore"))
        return 2
    try:
        ids = [m["id"] for m in json.loads(raw).get("data", [])]
    except Exception:
        print("    ✗ 返回不是标准 OpenAI 模型列表：" + raw[:200].decode("utf-8", "ignore"))
        return 2
    combos = [i for i in ids if i.startswith("combo:")]
    print("    模型总数 %d，其中链路 %d 条" % (len(ids), len(combos)))
    for c in combos[:20]:
        print("      " + c)
    if combos and len(combos) > 20:
        print("      ... 还有 %d 条" % (len(combos) - 20))

    if not models:
        models = combos[:5]
        if not models:
            print("\n没有找到 combo: 开头的链路，请显式传模型名，例如 combo:df-ofm")
            return 2
        print("\n未指定模型，自动选前 %d 条链路测试" % len(models))

    # 2) 逐个调用
    print("\n[2] 调用测试（max_tokens=300，给 reasoning 留空间）")
    ok = 0
    for m in models:
        body = {
            "model": m,
            "messages": [{"role": "user", "content": "用一句话说明你收到的这条消息是成功的。"}],
            "max_tokens": 300,
        }
        status, dt, raw = req(base + path, key, body, anthropic=anthropic)
        text, usage = "", ""
        try:
            j = json.loads(raw)
            if anthropic:
                text = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
                u = j.get("usage") or {}
                usage = "in %s / out %s" % (u.get("input_tokens"), u.get("output_tokens"))
            else:
                text = (j.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                u = j.get("usage") or {}
                usage = "%s tokens" % u.get("total_tokens")
        except Exception:
            text = raw[:200].decode("utf-8", "ignore")

        if status == 200 and text.strip():
            ok += 1
            flag = "✓ 有正文"
        elif status == 200:
            flag = "△ 200 但正文为空（多半是 reasoning 吃光额度，或该模型只回思考）"
        elif status == 404:
            flag = "✗ 404 模型名不存在（combo id 抄错 / 链成员全失效被丢弃）"
        elif status == 401:
            flag = "✗ 401 密钥无效"
        else:
            flag = "✗ 失败"
        print("  %-28s HTTP %-4s %5.1fs  %s  %s" % (m, status, dt, flag, usage))
        if text.strip():
            print("      " + text.strip().replace("\n", " ")[:120])
        elif status != 200:
            print("      " + text.replace("\n", " ")[:180])

    print("\n完成：%d/%d 条返回正文。" % (ok, len(models)))
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
