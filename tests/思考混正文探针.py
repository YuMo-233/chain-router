# -*- coding: utf-8 -*-
"""思考混进正文的实测探针（追加项）。

产出报告里「附加：思考混进正文的实测与结论」的全部计数，不手算：
  1) 读 DSH 会话 session.v4.jsonl.zstd，逐条 assistant/message 比较
     reasoning 块与 text 块的精确关系（最长公共子串 / 精确包含）。
  2) 纯逻辑：无标签推演 vs 有  thinking 标签，喂给 strip_reasoning_from_history，
     看 dropped 计数与 THINK_HINT 命中，证明「丢掉 0 段」是按标签判据的必然结果。

独立运行： python -I -X utf8 tests/思考混正文探针.py
（第 1 段需要系统里有 DSH 会话文件与 zstandard，找不到就跳过并打印 SKIP，不影响退出码）
"""
import sys, os, json, glob, difflib


def part_session():
    try:
        import zstandard
    except ImportError:
        print("SKIP 会话分析：未安装 zstandard")
        return
    root = os.path.expanduser("~/.dsh/sessions")
    if len(sys.argv) > 1:
        cands = [sys.argv[1]]
    else:
        # 只扫本工作区（chain-router-thinking）的会话，避免全盘解压拖时间
        cands = [p for p in glob.glob(os.path.join(root, "*chain-router-thinking*", "*", "session.v4.jsonl.zstd"))
                 if os.path.getsize(p) > 10000]
    if not cands:
        print("SKIP 会话分析：未找到 DSH 会话文件")
        return
    rows = []
    for p in cands:
        try:
            with open(p, "rb") as f:
                raw = zstandard.ZstdDecompressor().stream_reader(f).read()
        except Exception:
            continue
        for l in raw.split(bytes([10])):
            if not l.strip():
                continue
            try:
                o = json.loads(l)
            except ValueError:
                continue
            if not (isinstance(o, dict) and o.get("type") == "assistant/message"):
                continue
            m = (o.get("data") or {}).get("message") or {}
            c = m.get("content")
            if not isinstance(c, list):
                continue
            r = "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "reasoning")
            t = "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
            if r and t:
                rows.append((o.get("seq"), r, t))
    print("assistant 同时含 reasoning+text 块的消息数: %d" % len(rows))
    maxlcs, dup, dup_detail = 0, 0, []
    for seq, r, t in rows:
        sm = difflib.SequenceMatcher(None, r, t, autojunk=False)
        blk = sm.find_longest_match(0, len(r), 0, len(t))
        maxlcs = max(maxlcs, blk.size)
        if r in t or t in r:
            dup += 1
            dup_detail.append((seq, len(r), len(t), repr((r if r in t else t)[:20])))
    print("最长公共子串（跨全部消息的最大值，字符）: %d" % maxlcs)
    print("出现「整段精确包含」的消息数: %d" % dup)
    for d in dup_detail:
        print("  精确包含 seq=%s rlen=%d tlen=%d 被包含片段=%s" % d)
    print("公共子串 >= 100 字符的消息数: %d" % sum(1 for seq, r, t in rows
          if difflib.SequenceMatcher(None, r, t, autojunk=False).find_longest_match(0, len(r), 0, len(t)).size >= 100))
    for want in (797, 823, 841):
        for seq, r, t in rows:
            if seq == want:
                sm = difflib.SequenceMatcher(None, r, t, autojunk=False)
                blk = sm.find_longest_match(0, len(r), 0, len(t))
                print("  seq=%s reasoning_len=%d text_len=%d 最长公共子串=%d" % (seq, len(r), len(t), blk.size))


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def part_logic():
    from router import thinking
    untagged = (" → learns tag? Actually observe detects tag from content str. "
                "Then a member with tag style → apply_history puts content with <tag>. "
                "But wait, for tag style we need resolve → style tag.")
    tagged = "\u003cthink\u003e内部推演\u003c/think\u003e正文段落"
    for name, txt in (("无标签推演", untagged), ("有 think 标签", tagged)):
        body = {"messages": [{"role": "assistant", "content": txt}]}
        hit = bool(thinking.THINK_HINT.search(txt))
        thinking.strip_reasoning_from_history(body)
        after = body["messages"][0]["content"]
        print("%s：THINK_HINT 命中=%s，清洗后 content 改变=%s" % (name, hit, after != txt))


if __name__ == "__main__":
    print("===== 1. 会话实测（内容 vs 思考 精确关系） =====")
    part_session()
    print("===== 2. 纯逻辑（标签判据决定 dropped 计数） =====")
    part_logic()