"""大模型：OpenAI 兼容的对话补全接口（默认 DeepSeek）。

- 看图：把一帧画面以 base64 内联在请求体里发出去，不落盘、不产生公网链接。
- 文字：规律洞察、提醒解析。
密钥来自环境变量 DEEPSEEK_API_KEY / LLM_API_KEY，或设置面板里保存的本地文件。
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime

from .reminders import Reminder

ACTIVITIES = ("专注", "写字", "看手机", "喝水", "吃东西", "打盹", "离座", "其它")
ALERT_ACTIVITIES = ("看手机", "打盹")

VISION_SYSTEM = """你是一只住在桌面悬浮球里的小猫助手，负责看主人此刻在做什么。
只输出一个 JSON 对象，不要输出任何其它文字，也不要用代码块：
{"activity":"专注|写字|看手机|喝水|吃东西|打盹|离座|其它","confidence":0到1的小数,"say":"对主人说的一句话，不超过18个汉字","notable":true或false}
规则：
- activity 只能取上面八个值之一。看不清或不确定时填"其它"，confidence 填 0.3 以下。
- say 用口语，像小猫在说话。专注或写字时说一句鼓励，notable 为 false。
- 只有看手机、打盹、吃东西这类需要提醒的情况，notable 才为 true。
- 画面里没有人时 activity 填"离座"，notable 为 false。"""

INSIGHT_SYSTEM = """你是主人的学习搭子，一只小猫。下面是最近几天的学习状态统计，只有数字，没有画面。
说出你发现的 2 到 3 条规律，并给一条具体建议。
每条一行，以"- "开头，每条不超过 28 个汉字，不要写其它内容。"""

PARSE_SYSTEM = """把用户的一句提醒请求解析成 JSON，只输出 JSON 对象，不要输出其它文字：
{"due_at":"YYYY-MM-DDTHH:MM","text":"提醒内容","repeat":null,"interval_s":null}
repeat 只能是 null（一次性）、"daily"（每天同一时间）或 "interval"（每隔 interval_s 秒）。
text 里只留提醒内容，去掉时间和"提醒我"这类词。
判断不出时间时输出 {"error":"no_time"}。"""

_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class LLMError(Exception):
    """模型调用失败。消息里只有状态码和服务端返回的错误说明，不含密钥。"""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class VisionResult:
    activity: str
    confidence: float
    say: str
    notable: bool
    raw: str = ""


def _first_json_object(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def parse_vision_json(text: str) -> VisionResult:
    """从模型回复里取出 JSON。认不出来就当作"其它、没看清"，不抛异常。"""
    raw = (text or "").strip()
    obj = _first_json_object(raw)
    if obj is None:
        return VisionResult("其它", 0.0, "", False, raw)
    activity = str(obj.get("activity", "其它")).strip()
    if activity not in ACTIVITIES:
        activity = "其它"
    try:
        confidence = float(obj.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = min(1.0, max(0.0, confidence))
    say = str(obj.get("say", "")).strip().replace("\n", " ")[:28]
    notable = bool(obj.get("notable", False)) and activity in ALERT_ACTIVITIES and confidence >= 0.6
    return VisionResult(activity, confidence, say, notable, raw)


def parse_reminder_json(text: str) -> Reminder | None:
    obj = _first_json_object(text or "")
    if obj is None or obj.get("error"):
        return None
    try:
        due = datetime.fromisoformat(str(obj["due_at"]))
    except (KeyError, TypeError, ValueError):
        return None
    content = str(obj.get("text", "")).strip()[:60] or "时间到了"
    repeat = obj.get("repeat")
    if repeat not in (None, "daily", "interval"):
        repeat = None
    interval_s = None
    if repeat == "interval":
        try:
            interval_s = int(obj.get("interval_s") or 0)
        except (TypeError, ValueError):
            return None
        if interval_s <= 0:
            return None
    return Reminder(text=content, due_at=due, repeat=repeat, interval_s=interval_s)


def insight_user(stats: dict) -> str:
    return "统计如下（时长单位为分钟）：\n" + json.dumps(stats, ensure_ascii=False)


def parse_user(text: str, now: datetime) -> str:
    return f"当前时间：{now:%Y-%m-%d %H:%M}（{_WEEKDAYS[now.weekday()]}）\n用户说：{text}"


def _api_message(body: str) -> str:
    """从错误响应里取一句说明。"""
    try:
        data = json.loads(body)
    except ValueError:
        return body.strip()[:200] or "空响应"
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or err)[:200]
    if isinstance(err, str):
        return err[:200]
    if isinstance(data, dict):
        return str(data.get("message") or body.strip()[:200])
    return body.strip()[:200]


class OpenAICompatClient:
    """最小客户端，只用标准库。

    默认会带上 thinking={"type":"disabled"} 关掉思考模式（DeepSeek 默认开着，关掉响应更快）。
    服务端不认这个字段时自动去掉重试一次。
    """

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 45.0,
                 use_proxy: bool = True):
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = api_key
        self.model = model.strip()
        self.timeout = timeout
        self._send_thinking = True
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._openers = (urllib.request.build_opener(), direct) if use_proxy else (direct,)

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return self.base_url + "/chat/completions"

    def chat(self, system: str, user_content, max_tokens: int = 200, temperature: float = 0.2) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user_content})
        data = self._post({"model": self.model, "messages": messages,
                           "max_tokens": max_tokens, "temperature": temperature})
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("响应里没有内容") from None
        return (content or "").strip()

    def text(self, system: str, user: str, max_tokens: int = 400) -> str:
        return self.chat(system, user, max_tokens=max_tokens)

    def vision(self, jpeg: bytes, summary: str) -> VisionResult:
        if not jpeg:
            raise LLMError("没有可发送的画面")
        b64 = base64.b64encode(jpeg).decode("ascii")
        content = [
            {"type": "text", "text": f"本地传感器测得：{summary}\n请判断画面里的人此刻在做什么。"},
            {"type": "image_url",
             "image_url": {"url": "data:image/jpeg;base64," + b64, "detail": "low"}},
        ]
        return parse_vision_json(self.chat(VISION_SYSTEM, content, max_tokens=200))

    def _post(self, payload: dict) -> dict:
        if self._send_thinking:
            payload = {**payload, "thinking": {"type": "disabled"}}
        try:
            return self._send(payload)
        except LLMError as exc:
            if self._send_thinking and exc.status == 400:
                self._send_thinking = False
                payload.pop("thinking", None)
                return self._send(payload)
            raise

    def _send(self, payload: dict) -> dict:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json",
                   "Authorization": "Bearer " + self.api_key,
                   "User-Agent": "study-monitor-assistant/1.0"}
        last: Exception | None = None
        # 先按系统代理走；连不上（代理没开等）再直连一次
        for opener in self._openers:
            try:
                req = urllib.request.Request(self.endpoint, data=data, headers=headers, method="POST")
                with opener.open(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "ignore")
                raise LLMError(f"HTTP {exc.code}：{_api_message(body)}", exc.code) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
                continue
            except ValueError:
                raise LLMError("响应不是合法的 JSON") from None
        raise LLMError(f"连不上模型服务：{getattr(last, 'reason', last)}")
