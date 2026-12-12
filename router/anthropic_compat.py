"""anthropic_compat：Anthropic Messages 协议与 OpenAI Chat 协议互转。

方向A（Anthropic 入口）：客户端发 Anthropic /v1/messages → 翻成 OpenAI 请求
发给上游 → 响应翻回 Anthropic 事件。

方向B（Anthropic 上游）：OpenAI 客户端 → 供应商配 protocol="anthropic" → 请求
翻成 Anthropic /v1/messages → 响应翻回 OpenAI chunk。

协议细节全部交给 any-llm 的纯转换函数（它没有网络 IO），本模块只补它
不管的三件事，避免自己手搓协议：
  1. 字段名对齐：any-llm 认 reasoning 对象（{"reasoning":{"content":...}}），
     本项目 think_delta 产出的是平铺字符串 reasoning_content / reasoning。
  2. 流末收尾：any-llm 不生成 message_delta（stop_reason/usage）与 message_stop。
  3. 错误格式：OpenAI 的 {"error":{...}} → Anthropic 的
     {"type":"error","error":{...}}。

any-llm 没装时 available() 返回 False，OpenAI 路径完全不受影响。
"""

import json

_CACHE = {}


def _load():
    """惰性加载 any-llm 的转换函数。返回 dict，未安装返回 None。"""
    if "m" in _CACHE:
        return _CACHE["m"]
    try:
        from any_llm.utils.messages_compat import (
            messages_params_to_completion_params as _req,
            chat_completion_to_message_response as _resp,
            chat_completion_chunk_to_message_stream_events as _chunk,
            close_open_blocks as _close,
            StreamingState as _state,
        )
        from any_llm.types.messages import MessagesParams as _mparams
        from any_llm.types.completion import ChatCompletion as _comp
        from any_llm.types.completion import ChatCompletionChunk as _chunkcls
        _CACHE["m"] = {
            "req": _req, "resp": _resp, "chunk": _chunk, "close": _close,
            "state": _state, "mparams": _mparams, "comp": _comp,
            "chunkcls": _chunkcls,
        }
    except Exception:
        _CACHE["m"] = None
    return _CACHE["m"]


def available():
    return _load() is not None


# OpenAI finish_reason → Anthropic stop_reason
_STOP_MAP = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "refusal",
}

# OpenAI error.type → Anthropic error.type（Anthropic 只认这几类）
_ERR_MAP = {
    "invalid_request_error": "invalid_request_error",
    "authentication_error": "authentication_error",
    "permission_error": "permission_error",
    "not_found_error": "not_found_error",
    "rate_limit_error": "rate_limit_error",
    "overloaded_error": "overloaded_error",
    "api_error": "api_error",
}


def _fix_msg(msg):
    """把 message/delta 里的平铺 reasoning 字符串包成 any-llm 认的 reasoning 对象。"""
    if not isinstance(msg, dict):
        return
    rc = msg.get("reasoning_content")
    if rc is not None and msg.get("reasoning") is None:
        if isinstance(rc, str) and rc:
            msg["reasoning"] = {"content": rc}
    if isinstance(msg.get("reasoning"), str):
        msg["reasoning"] = {"content": msg["reasoning"]}


def _wrap_reasoning(obj):
    """把平铺的 reasoning_content/reasoning 字符串包成 any-llm 认的 reasoning 对象。

    就地修改，返回同一个对象。支持三种位置：顶层 message（少数上游）、
    顶层 delta（SSE 帧）、choices[i].message（标准非流式响应）。
    """
    if not isinstance(obj, dict):
        return obj
    _fix_msg(obj.get("delta"))     # SSE：reasoning 在顶层 delta 里
    _fix_msg(obj.get("message"))   # 顶层 message（非标准形状）
    for ch in obj.get("choices") or []:
        if isinstance(ch, dict):
            _fix_msg(ch.get("message"))   # 标准 ChatCompletion 形状
            _fix_msg(ch.get("delta"))     # 有些上游把 choices[i].delta 也这么给
    return obj


def _fill_defaults(data):
    """补 any-llm 校验里必填、但上游有时不发的字段。

    实测必填：id / created / model；非流式还要 usage.total_tokens。
    缺了这些 pydantic 直接抛 ValidationError，整条响应会被静默退化回 OpenAI
    格式——真实上游一般都给，但代理/自建上游常省略，容错比报错省事。
    """
    if not isinstance(data, dict):
        return data
    data.setdefault("id", "chatcmpl-anthropic-bridge")
    data.setdefault("object", "chat.completion")
    if not isinstance(data.get("created"), int):
        data["created"] = 0
    if not isinstance(data.get("model"), str) or not data.get("model"):
        data["model"] = "unknown"
    usage = data.get("usage")
    if isinstance(usage, dict) and usage.get("total_tokens") is None:
        p = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
        c = usage.get("completion_tokens") or usage.get("output_tokens") or 0
        if isinstance(p, int) and isinstance(c, int):
            usage["total_tokens"] = p + c
    for ch in data.get("choices") or []:
        if isinstance(ch, dict):
            ch.setdefault("index", 0)
    return data


# 官方 Anthropic 有、这个版本 any-llm 的 MessagesParams 还没有的字段。
# 它们翻不成 OpenAI 参数，丢掉是唯一合理处理；真正的拼写错误仍交给 pydantic 报错。
_OFFICIAL_ONLY = ("diagnostics", "speed", "user_profile_id", "workspace_id")


def _align_fields(body):
    """把官方 Anthropic 参数名对齐到 any-llm 的 MessagesParams 字段名。

    两处已知差异：
      - output_config（官方）== output_format（any-llm），结构化输出 format 与
        effort 都收在这一个字段里；
      - _OFFICIAL_ONLY 里那几个是官方新加的，any-llm 版本还没跟上。
    """
    if not isinstance(body, dict):
        return body
    d = dict(body)
    if "output_config" in d:
        oc = d.pop("output_config")
        d.setdefault("output_format", oc)
    for k in _OFFICIAL_ONLY:
        d.pop(k, None)
    return d


def anthropic_to_openai_request(body):
    """Anthropic /v1/messages 请求体 → OpenAI ChatCompletions 请求体。

    any-llm 返回的键名是 model_id，上游只认 model，这里改回来；
    stream 字段 any-llm 不输出，按客户端原意补上。

    any-llm 的 MessagesParams 是 extra=forbid，它和官方 Anthropic 的参数名
    有两处对不上：官方叫 output_config，any-llm 叫 output_format（语义相同，
    结构化输出 format 和 effort 都收在这一个字段里）。客户端按官方文档发就
    会被 pydantic 直接拒掉。这里先对齐再校验，代理不该因为库落后就不可用。
    """
    m = _load()
    if not m:
        raise RuntimeError("any-llm 未安装，Anthropic 入口不可用")
    body = _align_fields(body)
    params = m["mparams"].model_validate(body)
    out = m["req"](params)
    model = out.pop("model_id", None) or body.get("model") or ""
    out["model"] = model
    out["stream"] = bool(body.get("stream"))
    return out


def openai_to_anthropic_response(data):
    """OpenAI ChatCompletion dict → Anthropic Message dict。"""
    m = _load()
    if not m:
        raise RuntimeError("any-llm 未安装，Anthropic 入口不可用")
    _wrap_reasoning(data)
    _fill_defaults(data)
    comp = m["comp"].model_validate(data)
    msg = m["resp"](comp)
    return msg.model_dump(exclude_none=True)


def openai_error_type(kind):
    """把本项目的错误类型（KIND_TO_TYPE 那套）映射成 Anthropic 的错误枚举。"""
    return _ERR_MAP.get(str(kind or ""), "api_error")


def error_to_anthropic(obj):
    """OpenAI 风格错误体 → Anthropic 风格错误体。已经是 Anthropic 就原样返回。"""
    if not isinstance(obj, dict) or "error" not in obj:
        return obj
    if obj.get("type") == "error":
        return obj
    err = obj.get("error") or {}
    if not isinstance(err, dict):        # 有些错误是纯字符串
        err = {"message": str(err)}
    etype = err.get("type") or err.get("code") or ""
    return {
        "type": "error",
        "error": {
            "type": _ERR_MAP.get(str(etype), "api_error"),
            "message": err.get("message") or "上游返回了错误，但没有说明原因",
        },
    }


def _sse(ev_type, payload):
    return ("event: %s\ndata: %s\n\n" % (
        ev_type, json.dumps(payload, ensure_ascii=False))).encode("utf-8")


class SSETranslator:
    """OpenAI SSE 帧 → Anthropic SSE 事件的流式翻译器。

    逐帧喂入 feed()，逐帧产出 Anthropic 事件字节。看到 [DONE] 时自动补
    content_block_stop（未闭合块）+ message_delta + message_stop。
    """

    def __init__(self, model=""):
        m = _load()
        self.m = m
        self.state = m["state"]() if m else None
        if self.state is not None:
            self.state.model = model or "unknown"
        self._buf = b""          # 跨 feed 的残留字节（SSE 帧可能被切断）
        self._stop = None        # 最后见到的 finish_reason 对应的 stop_reason
        self._finished = False
        self._model = model
        self._usage = {}         # 上游原始帧累积的用量（OpenAI 口径），不依赖 any-llm

    def set_model(self, model):
        self._model = model or self._model
        if self.state is not None and model:
            self.state.model = model

    # ---- 单帧翻译 ----
    def _frame(self, raw):
        text = raw.decode("utf-8", "ignore").strip()
        if not text.startswith("data:"):
            return b""                      # 注释行 / event: 行，丢掉
        payload = text[5:].strip()
        if not payload:
            return b""
        if payload == "[DONE]":
            return self.finish()
        try:
            d = json.loads(payload)
        except Exception:
            return b""
        if not isinstance(d, dict):
            return b""
        if d.get("error"):
            return _sse("error", error_to_anthropic(d))
        # 用量先吃掉：无论后面翻译成败，流末那一帧的 input/cache 都要留住
        self._absorb_usage(d.get("usage"))
        _wrap_reasoning(d)
        _fill_defaults(d)
        for ch in d.get("choices") or []:
            fr = ch.get("finish_reason")
            if fr:
                self._stop = _STOP_MAP.get(fr, "end_turn")
        try:
            chunk = self.m["chunkcls"].model_validate(d)
            events = self.m["chunk"](chunk, self.state)
        except Exception:
            return b""                      # 单帧翻不动就算了，别把整条流搞断
        out = b""
        for ev in events:
            payload = ev.model_dump(exclude_none=True)
            if ev.type == "content_block_start" and payload.get("content_block", {}).get("type") == "tool_use":
                self._stop = self._stop or "tool_use"
            out += _sse(ev.type, payload)
        return out

    # ---- 用量累积（OpenAI 口径 → 拆成 Anthropic 三段）----
    def _absorb_usage(self, u):
        """从上游原始 usage 累积。

        OpenAI：prompt_tokens 是含缓存的整包，cached_tokens / cache_write_tokens
        是它的子集。Anthropic：input / cache_read / cache_creation 三段互斥、加总
        等于 prompt。拆法：input = prompt - cached - cache_write。
        """
        if not isinstance(u, dict) or not u:
            return
        def num(v):
            try:
                return int(v)
            except Exception:
                return None
        pt = num(u.get("prompt_tokens"))
        if pt is not None:
            self._usage["prompt"] = pt
        ct = num(u.get("completion_tokens"))
        if ct is not None:
            self._usage["completion"] = ct
        det = u.get("prompt_tokens_details")
        if isinstance(det, dict):
            c = num(det.get("cached_tokens"))
            if c is not None:
                self._usage["cached"] = c
            cw = num(det.get("cache_write_tokens"))
            if cw is not None:
                self._usage["cache_write"] = cw
            ccd = det.get("cache_creation_token_details")
            if isinstance(ccd, dict):
                a = num(ccd.get("ephemeral_5m_input_tokens"))
                b = num(ccd.get("ephemeral_1h_input_tokens"))
                if a is not None or b is not None:
                    self._usage["cache_write"] = max(self._usage.get("cache_write", 0) or 0,
                                                     (a or 0) + (b or 0))
                    self._usage["ccd"] = {"ephemeral_5m_input_tokens": a or 0,
                                          "ephemeral_1h_input_tokens": b or 0}

    # ---- 对外接口 ----
    def feed(self, data):
        if not self.m or self._finished or not data:
            return b""
        self._buf += data
        out = b""
        while True:
            i = self._buf.find(b"\n\n")
            if i < 0:
                break
            raw, self._buf = self._buf[:i], self._buf[i + 2:]
            out += self._frame(raw)
            if self._finished:              # [DONE] 已处理，后面不用再翻
                self._buf = b""
                break
        return out

    def finish(self):
        """补齐流末事件。幂等：已收尾返回空字节。"""
        if not self.m or self._finished:
            self._buf = b""
            return b""
        self._finished = True
        out = b""
        try:
            for ev in self.m["close"](self.state):
                out += _sse(ev.type, ev.model_dump(exclude_none=True))
            usage = {"output_tokens": int(self._usage.get("completion")
                                          or self.state.output_tokens or 0)}
            prompt = int(self._usage.get("prompt") or self.state.input_tokens or 0)
            if prompt > 0:
                cached = min(int(self._usage.get("cached") or 0), prompt)
                cw = min(int(self._usage.get("cache_write") or 0), prompt - cached)
                usage["input_tokens"] = max(0, prompt - cached - cw)
                usage["cache_read_input_tokens"] = cached
                usage["cache_creation_input_tokens"] = cw
                if self._usage.get("ccd"):
                    usage["cache_creation"] = self._usage["ccd"]
            out += _sse("message_delta", {
                "type": "message_delta",
                "delta": {"stop_reason": self._stop or "end_turn",
                          "stop_sequence": None},
                "usage": usage,
            })
        except Exception:
            pass
        out += _sse("message_stop", {"type": "message_stop"})
        return out


# ==================== 方向B：OpenAI 客户端 → Anthropic 上游 ====================

# 单独加载方向B需要的转换函数（避免跟方向A共用 _CACHE，惰性加载不互串）
_B_CACHE = {}


def _load_b():
    """惰性加载方向B转换函数（Anthropic provider 的 utils）。"""
    if "m" in _B_CACHE:
        return _B_CACHE["m"]
    try:
        from any_llm.providers.anthropic.utils import (
            _convert_params as _b_req,
            _convert_response as _b_resp,
            _create_openai_chunk_from_anthropic_chunk as _b_chunk,
        )
        import anthropic
        _B_CACHE["m"] = {
            "req": _b_req, "resp": _b_resp, "chunk": _b_chunk,
            "anthropic": anthropic,
        }
    except Exception:
        _B_CACHE["m"] = None
    return _B_CACHE["m"]


def available_b():
    """方向B是否可用（any-llm 的 anthropic provider 装了没有）。"""
    return _load_b() is not None


def openai_to_anthropic_request(body, model="", stream=None):
    """OpenAI ChatCompletions 请求体 → Anthropic messages.create kwargs。

    返回供 urllib 直接 POST 给 /v1/messages 的 dict（已把 model 补进去）。
    stream 显式传入，避免外层 body 里没写 stream 时翻错方向（流式当非流式发）。
    """
    m = _load_b()
    if not m:
        raise RuntimeError("any-llm Anthropic provider 未安装，Anthropic 上游不可用")
    from any_llm.types.completion import CompletionParams as _cparams
    # CompletionParams 只认 model_id，不认 OpenAI 的 model；先改名再喂进去
    d = dict(body)
    d["model_id"] = model or d.get("model") or "claude-3-5-sonnet-latest"
    d.pop("model", None)
    if stream is not None:
        d["stream"] = bool(stream)
    # CompletionParams 用 extra='forbid'：OpenAI 客户端常带 any-llm 不认识的字段
    # （reasoning_effort / metadata / top_k 等），直接喂 ValidationError。
    # 这里把不在 CompletionParams 白名单里的字段清掉，只保留 any-llm 知道的参数。
    _valid = set(_cparams.model_fields.keys())
    for k in list(d.keys()):
        if k not in _valid:
            d.pop(k, None)
    params = _cparams.model_validate(d)
    out = m["req"](params, provider_name="anthropic")
    out["model"] = model or body.get("model") or out.get("model") or "claude-3-5-sonnet-latest"
    # any-llm 把 temperature/top_p 等塞进 extra_body（SDK 封装），直连 HTTP 必须拍平
    extra = out.pop("extra_body", None)
    if isinstance(extra, dict):
        for k, v in extra.items():
            out.setdefault(k, v)
    return out


def anthropic_to_openai_response(msg):
    """Anthropic Message 对象 → OpenAI ChatCompletion dict。"""
    m = _load_b()
    if not m:
        raise RuntimeError("any-llm Anthropic provider 未安装")
    comp = m["resp"](msg)
    d = comp.model_dump(exclude_none=True)
    # any-llm 把 thinking 签名塞在 extra_content.anthropic.signature：
    # OpenAI 客户端不认这个键，而本项目 split_embedded_think
    # 走的是平铺 reasoning。这里拍平成 reasoning，跟方向A 的 _wrap_reasoning 对称。
    try:
        for ch in d.get("choices") or []:
            msg0 = ch.get("message") or {}
            ec = msg0.pop("extra_content", None)
            if isinstance(msg0.get("reasoning"), str) and msg0["reasoning"]:
                pass        # 已是平铺名，保持
            if ec:
                sig = ((ec.get("anthropic") or {}).get("signature")
                       if isinstance(ec, dict) else None)
                if sig:
                    msg0["reasoning_signature"] = sig
            ch["message"] = msg0
    except Exception:
        pass
    return d


class AnthropicChunkTranslator:
    """Anthropic SSE 流式事件 → OpenAI ChatCompletionChunk 的翻译器。

    用法：流式上游发回 Anthropic SSE，逐帧 feed(raw_bytes) → 产出 OpenAI chunk bytes。
    最后调用 finish() 补齐 usage-only 尾帧。
    """

    def __init__(self, model=""):
        m = _load_b()
        self.m = m
        self._finished = False
        self._model = model or "claude-3-5-sonnet-latest"
        self._usage_sent = False
        self._ta = None
        if m and m["anthropic"]:
            try:
                from anthropic.types.raw_message_stream_event import RawMessageStreamEvent
                import pydantic
                self._ta = pydantic.TypeAdapter(RawMessageStreamEvent)
            except Exception:
                self._ta = None

    def feed(self, data):
        if not self.m or self._finished or not data:
            return b""
        text = data.decode("utf-8", "ignore")
        out = b""
        for line in text.split("\n"):
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                d = json.loads(payload)
            except Exception:
                continue
            if self._ta:
                try:
                    obj = self._ta.validate_python(d)
                except Exception:
                    continue
            else:
                obj = d
            try:
                chunk = self.m["chunk"](obj, self._model)
                # 仅当是 usage-only tail 时才触发一次
                if chunk.usage and not chunk.choices:
                    if not self._usage_sent:
                        self._usage_sent = True
                        out += self._to_sse(chunk)
                else:
                    out += self._to_sse(chunk)
            except Exception:
                pass
        return out

    def _to_sse(self, chunk):
        d = chunk.model_dump(exclude_none=True)
        return ("data: %s\n\n" % json.dumps(d, ensure_ascii=False)).encode("utf-8")

    def finish(self):
        """流末收尾。注意：这里只吐 [DONE]，不带 finish_reason/usage。

        它只应在「确认上游正常结束」时被调用。断流（EOF 却没见到 message_stop /
        带 stop_reason 的 message_delta）**不能**靠这里补 [DONE] 伪装正常收尾——
        那会让上层 saw_finish 成立、把半截流记成成功、客户端"凭空停止"。
        是否正常收尾由 _AnthropicRespWrapper._readline_stream 用 _seen_finish 判定：
        真结束才调这里补 [DONE]，假结束改补 error 帧。
        """
        if not self.m or self._finished:
            return b""
        self._finished = True
        return b"data: [DONE]\n\n"
