"""Orchestrated runs: the closed red-blue loop as an in-process state machine with a persisted event log.

`controller` drives a run (baseline, arena, judge, verify, patch, human decision, regress, gate, release),
`ops` is its seam to the arena (in-process calls to the same repo/campaign/patcher/eval/gate functions the CLI loop
reaches over HTTP; tests swap in a stub), `events` persists every event before it wakes any reader.
"""
