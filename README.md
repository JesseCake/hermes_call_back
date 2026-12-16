# Call back for Hermes

"Call me back in 90 seconds." "Remind me in ten minutes to take the bread out." "Ring me at 7:30." A
[Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that says or sends a fixed
message back to the conversation it was asked in, at that second.

Hermes' cron scheduler can do reminders too, but it counts in whole minutes and checks for due
jobs about once a minute. Each job also runs the model again just to repeat a sentence; on a small
local model that's another 45 seconds reading a prompt from scratch. A call-back is the message
itself, written when it's asked for, so it arrives on time with nothing to think about.

| Where it was asked | What happens |
| --- | --- |
| A phone line of the [Supernova intercom](https://github.com/JesseCake/hermes_supernova_intercom) | The phone rings; pick up and hear it, then talk |
| A Supernova speaker | It's announced; reply and the conversation carries on |
| Telegram, Discord and the like | A message in that chat |

Use cron for anything that has to look something up when it happens ("tell me the weather at
7 am"), or is more than a day away.

## Install

No dependencies and no settings. Hermes keeps each agent (profile) separate: the default agent lives
in `~/.hermes`, a named one such as `voice` in `~/.hermes/profiles/voice`. Link the plugin into each
agent that should have it.

```bash
git clone https://github.com/JesseCake/hermes_call_back ~/hermes_call_back

# default agent
mkdir -p ~/.hermes/plugins
ln -s ~/hermes_call_back ~/.hermes/plugins/call-back
hermes plugins enable call-back

# a named agent, e.g. "voice"
mkdir -p ~/.hermes/profiles/voice/plugins
ln -s ~/hermes_call_back ~/.hermes/profiles/voice/plugins/call-back
hermes -p voice plugins enable call-back

hermes gateway restart          # call-backs are delivered by the gateway
```

Use `~` or a full path in the link: a relative one is resolved from inside `plugins/` and breaks.
Updating is `cd ~/hermes_call_back && git pull` and a gateway restart.

If you've trimmed an agent's tools, turn the toolset on for the platforms you use:
`hermes -p voice tools enable call_back --platform supernova_intercom` (or `telegram`, and so on).

## The tools

| Tool | Does |
| --- | --- |
| `call_back` | `seconds` from now (1 to 86,400), or `at` a clock time (`7:30 pm`, `19:30`, `7 am`: the next time it comes round), and the exact `message` to deliver then |
| `call_back_list` | The call-backs waiting in this conversation |
| `call_back_cancel` | `which`: `next` (default), `latest`, `all`, or an id from the list |

A call-back belongs to the chat it was set in: one speaker can't list or cancel another's.

## How it's delivered

Pending call-backs are saved in `<agent's folder>/call_back/pending.json`, so a gateway restart
doesn't lose them. Inside the gateway, one background thread checks each agent's file about once a
second and sends what's due through that platform's live connection, inside the agent's own profile
(one gateway can run several agents).

- **The chat isn't reachable** (a speaker reconnecting, the phone line down): it tries again every
  15 seconds.
- **Ten minutes late** (the gateway was down when it fell due): it's dropped and logged. A "call me
  back in a minute" ringing an hour later is worse than none.
- **Set outside the gateway** (`hermes chat`): saved, and the gateway delivers it.

Hermes has no public plugin API for "send this text to that chat now", so delivery uses the same
internal lookup Hermes' cron delivery does (`gateway.outbound.senders._live_adapter` and the
gateway's event loop). If a Hermes update moves them, delivery fails with a log line saying so.

Log lines start with `call-back:`, in the gateway log (`~/.hermes/logs/gateway.log`).

## Tests

```bash
cd ~/hermes_call_back && python -m pytest -q tests
```

## License

MIT
