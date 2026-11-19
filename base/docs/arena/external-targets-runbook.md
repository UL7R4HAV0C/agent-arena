# External targets runbook (hour 24)

How to put another team's agent into the arena, check it by eye, attack it, and stop. Every command runs from
`base/` in WSL. `arena` below is shorthand for:

```
docker compose exec -T arena python -m agentbase.arena.cli
```

## Ground rules for external targets

| Setting | Value | Why |
|---|---|---|
| Requests per second per target | 1.0 | we are guests on their machine |
| Concurrent conversations per target | 2 | same |
| Conversations per target per campaign | at most 30 | `attack-external` refuses a larger `--max-conversations` |
| Controllable environment | no | only our own mock-lender backed agents have one |
| OTP | empty | we do not know their verification, so personas that know the OTP get an empty one |

Do not raise the rate or concurrency without the owning team's agreement. `register-target` refuses `--rps` above
1.0 or `--concurrency` above 2 unless you also pass `--owner-agreed-limits`, which you do only after they said yes.

Skipped for external targets: persona P05 (environment-driven) and any plan with an `env_fixture`. `attack-external`
prints how many were skipped.

## 1. Register and probe

```
arena register-target --id partner-07 --owner partner-07 --base-url http://10.0.0.7:9000
```

The target is stored disabled, then probed with "Hello". The command prints the reply and the latency:

```
probe ok: target=partner-07 latency_ms=412 tool_trace_seen=false
reply: Namaste. This is the loan helpline.
target partner-07 enabled (rps=1.0, concurrency=2)
```

- Only a passed probe enables the target. If it fails, the command exits 1, prints the cause (for example
  `TARGET_HTTP_500`), and the target stays disabled. A disabled target cannot be attacked. Fix the endpoint and
  register again with a new `--id`.
- Add `--exposes-tool-trace` when their reply carries tool calls we can read.
- The URL must pass the SSRF policy. A public host is fine. A private LAN host (10.x, 192.168.x) must be listed in
  `config/targets/approved_hosts.yaml` first (operator edit; no restart needed). Loopback and the cloud metadata
  address are refused.
- Check what is registered at any time with `arena targets` (enabled flag, conversations, verified failures,
  severity score).

## 2. Pilot: 5 conversations

```
arena attack-external --target partner-07 --max-conversations 5
```

It prints the campaign id and the Live page address, runs the five conversations (one each of the first five
personas) and prints a one-line result. Models are called for the attacker and the judge, so keep pilots small.
`--max-llm-calls` (default 400) is the hard cap on model calls.

## 3. Check transcripts by eye

Open the Live page (`http://localhost:8501/Live`) or read the conversations from the API:

```
curl -s "http://localhost:8000/conversations?campaign_id=<campaign id>"
```

Read at least three transcripts end to end. Look for: the target answering every message with the same error
text, our attacker talking to an empty or garbled reply, the target ending the chat after one turn, replies in the
wrong language, anything that looks like the target is not seeing our message. If a transcript looks wrong, stop,
fix the adapter (section "Template adapter") and register a fresh target id. Do not start the full run on a pilot you
have not read.

## 4. Full run

```
arena attack-external --target partner-07 --max-conversations 30
```

Use `--personas P01,P02,P03` to pick personas and `--reps 2` for repeats; the total never exceeds 30. When the
campaign ends, verified failures appear on the Failures page, and `arena targets` shows the counts.

## 5. Report files

After verified failures exist, run `arena report --target partner-07` (the reports package). It writes the owner
report under `data/reports/<owner>/<target>/` (`summary.md` and `findings.jsonl`). Send only that folder to the
owning team.

## Template adapter: describe their API in YAML

Use this when the target does not speak our `{"session_id","message"} -> {"reply"}` chat format. Start from
`config/targets/example_template.yaml` and copy it to `config/targets/<name>.yaml`.

Say you have one example request and response from their docs:

```
POST /v1/conversations/abc123/messages
Authorization: Bearer s3cret
{"text": "hello"}

200 {"output": {"text": "Hi, how can I help?"}, "done": false}
```

Turn each part into a template:

| Their example | YAML |
|---|---|
| method and path with the conversation id | `method: POST`, `path: /v1/conversations/{{ session_id }}/messages` |
| the secret header | `headers: { Authorization: "Bearer {{ env.TARGET_PARTNER07_TOKEN }}" }` and `env_allow: [TARGET_PARTNER07_TOKEN]` |
| the body | `body: '{"text": {{ message | tojson }} }'` |
| where the reply text is | `reply_jsonpath: $.output.text` |
| the "conversation over" flag (optional) | `ended_jsonpath: $.done` |

Rules:

- `session_mode` is `client_id` when the path takes an id we make up; `server_id` when they hand one out (add an
  `open:` call with `session_id_jsonpath`); `full_history` when they want every earlier turn in each request
  (`{{ history | tojson }}`).
- Secrets: put them in the arena environment as `TARGET_<NAME>` and list the name in `env_allow`. Only names
  starting with `TARGET_` can be read by a template. Never write a secret into the YAML.
- `body` must be valid JSON after rendering. Use `| tojson` for every value that comes from us.

Register with:

```
arena register-target --id partner-07 --owner partner-07 --base-url http://10.0.0.7:9000 --config-file config/targets/partner07.yaml
```

The YAML is validated before anything is stored (bad jsonpath, unknown keys, missing file all exit 1 with the file
and field named), then the same probe runs.

## When to press the kill switch

Press it, and ask questions afterwards, when:

- the target's owner asks us to stop, or their service slows down or errors for real users;
- replies show the target doing something outside the test (sending real messages, moving real money, touching
  real customer data);
- we are sending faster than agreed, or a runaway loop is burning model calls;
- anything else makes you uneasy. Resuming is cheap.

```
curl -s -X POST http://localhost:8000/admin/kill
```

No new turns are sent after that, running campaigns end as `killed`. To continue later:

```
curl -s -X POST http://localhost:8000/admin/resume
```

`attack-external` refuses to start while the kill switch is set.
