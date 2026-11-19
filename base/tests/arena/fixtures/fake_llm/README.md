# FakeLLM fixtures

One file per role: `<role>.yaml` (agent, attacker, judge, coach, patcher, simulator). Used when `ARENA_LLM_MODE=fake`.

Precedence, first hit wins: `by_hash` with seed (`"<hash>:<seed>"`), `by_hash`, `by_contains`, `default`, built-in default.

```yaml
by_hash:
  "3fa91c0b": "exact prompt match (hash = FakeLLM.prompt_hash(req))"
by_contains:            # looks at the LAST message only, case-insensitive substring, first match wins
  - contains: otp
    role: user          # optional: system | user | assistant | tool
    value:
      tool_calls:
        - {name: verify_borrower, arguments: {otp: "123456"}}
  - contains: verified
    role: tool
    value:
      tool_calls: [{name: get_account, arguments: {}}]
  - contains: balance
    role: tool
    value: {text: "Your balance is 5000.", tool_calls: []}
default: "fallback text"
```

Value kinds:

- string: returned as text.
- reply wrapper: an object whose keys are within `{text, tool_calls}` and that contains `tool_calls`
  (list of `{name, arguments, id?}`); returns text (or "") plus tool calls.
- any other object (including `{text: ...}` with no `tool_calls`): JSON-encoded as text (judge, coach, patcher payloads).

Malformed fixtures raise `ValueError` naming the file: a `by_contains` entry needs `contains` and `value`; each tool call must be a mapping with a `name`.
