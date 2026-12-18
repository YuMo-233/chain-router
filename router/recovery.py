"""一次下游请求的恢复状态。上游连接可以更换，已交付的内容不能回滚。"""
import json
import re


ECHO_WINDOW = 300
ECHO_MIN = 12
MAX_CONTINUATIONS = 12


class TextReplay:
    """过滤思考插回正文后，按字符完整重放的上一段正文。"""

    def __init__(self):
        self.current = []
        self.size = 0
        self.previous = ''
        self.matched = 0
        self.discarded = 0

    def boundary(self):
        if self.size:
            if 16 <= self.size <= ECHO_WINDOW and len(self.current) > 1:
                self.previous = ''.join(self.current)
            else:
                self.previous = ''
            self.current.clear()
            self.size = 0

    def flush(self):
        text = self.previous[:self.matched]
        self.previous = ''
        self.matched = 0
        return text

    def feed(self, text, record=True):
        """认领上一段的完整复述并去重。

        record=False 用于「到帧时已经喂过、只是推迟到这时才发」的补发段：复述去重照做，
        但不再把这段记进 current/size——重复记账会让下一段 boundary 记下的复述窗口出错。
        """
        if not text:
            return text
        if self.previous:
            remaining = self.previous[self.matched:]
            limit = min(len(text), len(remaining))
            matched = 0
            while matched < limit and text[matched] == remaining[matched]:
                matched += 1
            self.matched += matched
            if self.matched == len(self.previous):
                # 完整复述才丢弃；同一帧里跟在后面的新正文继续放行。
                text = text[matched:]
                self.previous = ''
                self.matched = 0
                self.discarded += 1
            elif matched < len(text):
                # 只复述了开头就分岔，扣住的前缀和新帧都不能丢。
                text = self.previous[:self.matched] + text[matched:]
                self.previous = ''
                self.matched = 0
            else:
                return ''
        if not text:
            return ''
        if record:
            self.size += len(text)
            if self.size <= ECHO_WINDOW:
                self.current.append(text)
            else:
                self.current.clear()
        return text


class ToolBatch:
    """一次上游尝试的工具帧，整批校验通过后才能交付。"""

    def __init__(self):
        self.frames = []
        self.names = {}
        self.args = {}
        self.invalid = False

    def add(self, calls, line):
        self.frames.append(line)
        if not isinstance(calls, list):
            self.invalid = True
            return
        for call in calls:
            if not isinstance(call, dict):
                self.invalid = True
                continue
            index = call.get('index', 0)
            if not isinstance(index, int) or index < 0:
                self.invalid = True
                continue
            # 只有 id 的帧也占一个位置，否则同批其他调用完整时会漏掉这个残片。
            self.names.setdefault(index, [])
            self.args.setdefault(index, [])
            func = call.get('function', {})
            if not isinstance(func, dict):
                self.invalid = True
                continue
            for key, chunks in (('name', self.names), ('arguments', self.args)):
                value = func.get(key)
                if isinstance(value, str):
                    chunks[index].append(value)
                elif value is not None:
                    self.invalid = True

    def complete(self):
        if self.invalid or not self.names:
            return False
        for index, parts in self.names.items():
            if not ''.join(parts).strip():
                return False
            raw = ''.join(self.args[index])
            if raw.strip():
                try:
                    json.loads(raw)
                except (ValueError, RecursionError):
                    return False
        return True


class StreamRecovery:
    """每个请求只唤醒一次。重拨和换人都从同一份原始历史重建请求。"""

    def __init__(self):
        self.prefix = ''
        self.delivered = False
        self.woke = False
        self.hops = 0
        self.error = None
        self.terminal = None
        self.action = None
        self.thought = ''
        self.retry_tool = False

    def interrupt(self, error, text, *, tool, can_continue):
        """只接收本次实际下发的正文。返回下一步，由路由循环负责派发。

        错误分两类：换人/续写/唤醒这些「网关内部接着办」的，是中间失败，只留在
        error 里给日志和调用记录；只有收手（stop）才是要发给客户端的终局错误，
        记进 terminal，由 finish_truncated 写出。中间失败绝不写进 terminal——
        否则先失败的成员会把后面成员成功后的终局结论盖掉。
        """
        if self.delivered:
            action = 'stop'
        elif tool:
            self.retry_tool = True
            if not self.woke:
                self.woke = True
                action = 'wake'
            else:
                action = 'handoff'
        elif can_continue and self.hops < MAX_CONTINUATIONS:
            self.hops += 1
            action = 'handoff' if self.retry_tool else 'continue'
        else:
            action = 'stop'
        self.error = error
        self.prefix += text
        if action == 'stop':
            self.terminal = error
        return action

    def echo_ready(self, held):
        if len(held) < ECHO_WINDOW:
            return False
        # 字数超过窗口时仍可能在逐字重发完整前缀，等确认重复结束再放行。
        head = re.sub(r'\s+', '', held)
        return not re.sub(r'\s+', '', self.prefix).startswith(head)

    def trim_echo(self, held):
        sent = re.sub(r'\s+', '', self.prefix)
        positions = [i + 1 for i, char in enumerate(held) if not char.isspace()]
        incoming = ''.join(held[i - 1] for i in positions)
        if sent and (len(sent) >= ECHO_MIN or self.retry_tool):
            if incoming.startswith(sent):
                return held[positions[len(sent) - 1]:]
            if len(incoming) >= ECHO_MIN and sent.startswith(incoming):
                return ''
        for length in range(min(len(sent), len(incoming), ECHO_WINDOW), ECHO_MIN - 1, -1):
            if sent.endswith(incoming[:length]):
                return held[positions[length - 1]:]
        return held

    def request_body(self, body):
        if not self.prefix and not self.retry_tool and not self.thought:
            return body
        messages = list(body.get('messages') or [])
        if self.prefix or not self.retry_tool:
            assistant = {'role': 'assistant', 'content': self.prefix}
            if self.thought and not self.retry_tool:
                assistant['reasoning_content'] = self.thought
            messages.append(assistant)
        if self.retry_tool and (self.prefix or self.action == 'wake'):
            messages.append({'role': 'user', 'content':
                             '（系统提示：你刚才的工具调用没有完整发出，也没有执行。）\n'
                             '请接着继续完成任务。需要调用工具就直接调用，否则继续正文。'})
        return dict(body, messages=messages)
