"""call-back: say or send a fixed message back to this conversation after a delay, to the second.

Tools: ``call_back`` (set one), ``call_back_list`` and ``call_back_cancel``. They act on the chat
the tool is called from; scheduler.py delivers them.
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from . import store
from .scheduler import SCHEDULER

TOOLSET = "call_back"

# Said by Supernova speakers while a tool runs (any plugin may define this; nothing else reads it).
SPOKEN_CUES = {"call_back": "Setting that up."}

_CALL_BACK = {
    "name": "call_back",
    "description": (
        "Say or send a message back to the user in THIS conversation after a delay, to the second: "
        "\"call me back in a minute\", \"remind me in 10 minutes to take the bread out\", \"tell me in "
        "30 seconds\". On a phone line it rings the phone, on a speaker it's announced, in a chat it's "
        "a message. The message is delivered exactly as written, with no thinking at the time, so "
        "write the complete words to say then, e.g. \"Hi Jesse, here's the call back you asked for.\" "
        f"Up to {store.MAX_DELAY_S // 3600} hours ahead. For anything that has to look something up "
        "when it happens (\"tell me the weather at 7\"), use a cron job instead."),
    "parameters": {
        "type": "object",
        "properties": {
            "seconds": {"type": "integer", "minimum": 1, "maximum": store.MAX_DELAY_S,
                        "description": "How long from now, in seconds: 30, 90, 600 (10 minutes), 3600 (an hour)."},
            "message": {"type": "string",
                        "description": "The exact words to say or send then, written to the user."},
        },
        "required": ["seconds", "message"],
    },
}

_LIST = {
    "name": "call_back_list",
    "description": "The call-backs still waiting in this conversation: when each is due and what it says.",
    "parameters": {"type": "object", "properties": {}},
}

_CANCEL = {
    "name": "call_back_cancel",
    "description": "Cancel call-backs in this conversation: the next one due (default), the latest one set, all of them, or one by id.",
    "parameters": {
        "type": "object",
        "properties": {
            "which": {"type": "string",
                      "description": "\"next\" (default), \"latest\", \"all\", or an id from call_back_list."},
        },
    },
}


def _ok(payload: dict) -> str:
    return json.dumps({"success": True, **payload}, ensure_ascii=False)


def _err(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


def _home():
    from hermes_constants import get_hermes_home
    return get_hermes_home()


def _chat() -> tuple[str, str]:
    """(platform, chat_id) of the conversation this tool call belongs to; ("", "") outside one."""
    from gateway.session_context import get_session_env
    return get_session_env("HERMES_SESSION_PLATFORM", ""), get_session_env("HERMES_SESSION_CHAT_ID", "")


def _when(ts: float) -> str:
    """"6:52:10 pm" (with the day when it isn't today), in Hermes' time zone."""
    try:
        from hermes_time import now
        tz = now().tzinfo
    except Exception:
        tz = None
    at = datetime.datetime.fromtimestamp(ts, tz)
    today = datetime.datetime.now(tz).date()
    hour = at.hour % 12 or 12
    clock = f"{hour}:{at:%M:%S} {'am' if at.hour < 12 else 'pm'}"
    return clock if at.date() == today else f"{at:%A} {clock}"


def _describe(entry: dict) -> dict:
    return {"id": entry["id"], "due": _when(entry["due"]), "message": entry["message"]}


def call_back(params: dict | None = None, **_: Any) -> str:
    params = params or {}
    platform, chat_id = _chat()
    if not platform or not chat_id or platform in ("cli", "local", "cron"):
        return _err("A call-back needs a conversation to come back to (a speaker, phone line or chat); "
                    "this one has none.")
    try:
        seconds = int(params.get("seconds"))
    except (TypeError, ValueError):
        return _err("seconds must be a whole number of seconds from now.")
    if not 1 <= seconds <= store.MAX_DELAY_S:
        return _err(f"seconds must be between 1 and {store.MAX_DELAY_S}; further ahead, use a cron job.")
    message = str(params.get("message") or "").strip()
    if not message:
        return _err("message is required: the exact words to say or send then.")
    home = _home()
    entry = store.add(home, platform=platform, chat_id=chat_id, message=message, seconds=seconds)
    SCHEDULER.watch(home)
    return _ok({**_describe(entry),
                "note": "Set. It will be delivered then by itself; there's nothing else to do."})


def call_back_list(params: dict | None = None, **_: Any) -> str:
    platform, chat_id = _chat()
    pending = store.for_chat(_home(), platform, chat_id)
    return _ok({"call_backs": [_describe(e) for e in pending]})


def call_back_cancel(params: dict | None = None, **_: Any) -> str:
    platform, chat_id = _chat()
    which = str((params or {}).get("which") or "next").strip() or "next"
    gone = store.cancel(_home(), platform, chat_id, which)
    if not gone:
        return _err("There was no call-back like that waiting in this conversation.")
    return _ok({"cancelled": [_describe(e) for e in gone]})


def register(ctx) -> None:
    for schema, handler in ((_CALL_BACK, call_back), (_LIST, call_back_list), (_CANCEL, call_back_cancel)):
        ctx.register_tool(name=schema["name"], toolset=TOOLSET, schema=schema, handler=handler)
    # Deliver this agent's call-backs, including any saved before a restart.
    SCHEDULER.watch(_home())


__all__ = ["register"]
