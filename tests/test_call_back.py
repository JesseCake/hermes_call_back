"""Call-backs are kept, delivered once when due, retried while the chat is away, and never stale."""

import importlib
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN.parent))
plugin = importlib.import_module(PLUGIN.name)
store = importlib.import_module(f"{PLUGIN.name}.store")
scheduler = importlib.import_module(f"{PLUGIN.name}.scheduler")

T0 = 1_800_000_000.0


class Deliveries:
    def __init__(self, fail_with=None):
        self.sent, self.fail_with = [], fail_with

    def __call__(self, home, entry):
        if self.fail_with:
            raise self.fail_with
        self.sent.append((entry["platform"], entry["chat_id"], entry["message"]))


def _sched(home, deliveries):
    s = scheduler.Scheduler(deliver_fn=deliveries, in_gateway=lambda: True)
    s.homes.add(home)
    return s


def test_delivered_once_when_due(tmp_path):
    store.add(tmp_path, platform="supernova_intercom", chat_id="officedesk", message="Hi Jesse.",
              seconds=90, now=T0)
    d = Deliveries()
    s = _sched(tmp_path, d)
    s.tick(now=T0 + 89)
    assert d.sent == []
    s.tick(now=T0 + 90)
    s.tick(now=T0 + 91)
    assert d.sent == [("supernova_intercom", "officedesk", "Hi Jesse.")]
    assert store.for_chat(tmp_path, "supernova_intercom", "officedesk") == []


def test_survives_a_restart(tmp_path):
    store.add(tmp_path, platform="telegram", chat_id="42", message="Bread!", seconds=60, now=T0)
    d = Deliveries()
    _sched(tmp_path, d).tick(now=T0 + 61)  # a new scheduler reads the saved file
    assert d.sent == [("telegram", "42", "Bread!")]


def test_retried_while_the_chat_is_away_then_delivered(tmp_path):
    store.add(tmp_path, platform="supernova_intercom", chat_id="kitchen", message="Tea.", seconds=10, now=T0)
    away = Deliveries(fail_with=scheduler.NotReady("not connected"))
    _sched(tmp_path, away).tick(now=T0 + 10)
    [waiting] = store.for_chat(tmp_path, "supernova_intercom", "kitchen")
    assert waiting["retry_at"] == T0 + 10 + scheduler.RETRY_S
    back = Deliveries()
    s = _sched(tmp_path, back)
    s.tick(now=T0 + 11)
    assert back.sent == []
    s.tick(now=T0 + 10 + scheduler.RETRY_S)
    assert back.sent == [("supernova_intercom", "kitchen", "Tea.")]


def test_stale_call_back_is_dropped(tmp_path):
    store.add(tmp_path, platform="telegram", chat_id="42", message="Old.", seconds=60, now=T0)
    d = Deliveries()
    _sched(tmp_path, d).tick(now=T0 + 60 + store.STALE_S + 1)
    assert d.sent == [] and store.for_chat(tmp_path, "telegram", "42") == []


def test_nothing_delivered_outside_the_gateway(tmp_path):
    store.add(tmp_path, platform="telegram", chat_id="42", message="Hi.", seconds=1, now=T0)
    d = Deliveries()
    s = scheduler.Scheduler(deliver_fn=d, in_gateway=lambda: False)
    s.homes.add(tmp_path)
    if s.in_gateway():
        s.tick(now=T0 + 5)
    assert d.sent == [] and len(store.for_chat(tmp_path, "telegram", "42")) == 1


def test_cancel_next_latest_all_and_by_id(tmp_path):
    a = store.add(tmp_path, platform="p", chat_id="c", message="a", seconds=300, now=T0)
    b = store.add(tmp_path, platform="p", chat_id="c", message="b", seconds=60, now=T0 + 1)
    c = store.add(tmp_path, platform="p", chat_id="c", message="c", seconds=600, now=T0 + 2)
    other = store.add(tmp_path, platform="p", chat_id="elsewhere", message="x", seconds=60, now=T0)
    assert [e["id"] for e in store.cancel(tmp_path, "p", "c", "next")] == [b["id"]]
    assert [e["id"] for e in store.cancel(tmp_path, "p", "c", "latest")] == [c["id"]]
    assert [e["id"] for e in store.cancel(tmp_path, "p", "c", a["id"])] == [a["id"]]
    assert store.cancel(tmp_path, "p", "c", "all") == []
    assert [e["id"] for e in store.cancel(tmp_path, "p", "elsewhere", "all")] == [other["id"]]


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin, "_home", lambda: tmp_path)
    monkeypatch.setattr(plugin, "_chat", lambda: ("supernova_intercom", "officedesk"))
    monkeypatch.setattr(plugin.SCHEDULER, "watch", lambda home: None)
    return tmp_path


def test_tool_sets_lists_and_cancels(chat):
    out = json.loads(plugin.call_back({"seconds": 90, "message": "Hi Jesse, your call back."}))
    assert out["success"] and out["message"] == "Hi Jesse, your call back."
    listed = json.loads(plugin.call_back_list({}))["call_backs"]
    assert [e["id"] for e in listed] == [out["id"]]
    assert json.loads(plugin.call_back_cancel({}))["cancelled"][0]["id"] == out["id"]
    assert json.loads(plugin.call_back_list({}))["call_backs"] == []


@pytest.mark.parametrize("params", [
    {"seconds": 0, "message": "x"}, {"seconds": store.MAX_DELAY_S + 1, "message": "x"},
    {"seconds": "soon", "message": "x"}, {"seconds": 30, "message": "  "},
    {"message": "x"}, {"at": "7", "message": "x"}, {"at": "13 pm", "message": "x"},
    {"at": "25:00", "message": "x"}, {"at": "7:30", "seconds": 30, "message": "x"},
])
def test_tool_refuses_bad_arguments(chat, params):
    assert not json.loads(plugin.call_back(params))["success"]


def test_tool_needs_a_conversation(chat, monkeypatch):
    monkeypatch.setattr(plugin, "_chat", lambda: ("cli", "local"))
    assert not json.loads(plugin.call_back({"seconds": 30, "message": "x"}))["success"]


@pytest.mark.parametrize("at, expected", [
    ("7:30 pm", 30 * 60), ("19:30", 30 * 60), ("7:30:15 p.m.", 30 * 60 + 15), ("8 pm", 3600),
    ("7:00 pm", 0 + 24 * 3600), ("6:59 pm", 24 * 3600 - 60), ("7 am", 12 * 3600), ("noon", 17 * 3600),
    ("midnight", 5 * 3600), ("12:30 am", 5 * 3600 + 1800),
])
def test_clock_times(at, expected):
    import datetime
    now = datetime.datetime(2026, 12, 16, 19, 0, 0)
    assert plugin.seconds_until(at, now) == expected


def test_tool_takes_a_clock_time(chat):
    out = json.loads(plugin.call_back({"at": "11:59 pm", "message": "Bed time."}))
    assert out["success"] and out["message"] == "Bed time."
