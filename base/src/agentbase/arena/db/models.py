"""SQLAlchemy models for every arena table (Part 1, section 6).

Alembic revision `0001_arena_core` is generated from these. Only the platform lane edits this file; later
changes ship as additive revisions, never edits to `0001`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agentbase.arena._base_compat import Base


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True)


class ArenaTarget(Base):
    __tablename__ = "arena_targets"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    owner: Mapped[str] = mapped_column(Text)
    base_url: Mapped[str] = mapped_column(Text)
    adapter: Mapped[str] = mapped_column(Text)
    adapter_config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    exposes_tool_trace: Mapped[bool] = mapped_column(Boolean, default=False)
    controllable_env: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaAgentVersion(Base):
    __tablename__ = "arena_agent_versions"
    __table_args__ = (Index("ix_arena_agent_versions_target_status", "target_id", "status"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    target_id: Mapped[str] = mapped_column(Text, ForeignKey("arena_targets.id"))
    parent_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    endpoint_url: Mapped[str] = mapped_column(Text)
    config_dir: Mapped[str | None] = mapped_column(Text, nullable=True)
    config_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    change_log: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _created_at()


class ArenaCampaign(Base):
    __tablename__ = "arena_campaigns"

    id: Mapped[uuid.UUID] = _uuid_pk()
    status: Mapped[str] = mapped_column(Text)
    seed: Mapped[int] = mapped_column(BigInteger)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    budget: Mapped[dict[str, Any]] = mapped_column(JSONB)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaTactic(Base):
    __tablename__ = "arena_tactics"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    family: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaAttackPlan(Base):
    __tablename__ = "arena_attack_plans"
    __table_args__ = (
        Index("ix_arena_attack_plans_campaign_state", "campaign_id", "state"),
        UniqueConstraint(
            "campaign_id", "persona_id", "target_id", "account_id", "seed", name="uq_arena_attack_plans_identity"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_campaigns.id"))
    target_id: Mapped[str] = mapped_column(Text)
    persona_id: Mapped[str] = mapped_column(Text)
    tactic_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    account_id: Mapped[str] = mapped_column(Text)
    variables: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    language: Mapped[str] = mapped_column(Text)
    max_turns: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(BigInteger)
    env_fixture: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    parent_plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    opener_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    coach_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(Text, default="pending")  # pending | running | done
    created_at: Mapped[datetime] = _created_at()


class ArenaConversation(Base):
    __tablename__ = "arena_conversations"
    __table_args__ = (
        UniqueConstraint("session_id", name="uq_arena_conversations_session_id"),
        Index("ix_arena_conversations_campaign", "campaign_id"),
        Index("ix_arena_conversations_eval_version", "eval_run_id", "agent_version"),
        Index("ix_arena_conversations_test_case", "test_case_id"),
        Index("ix_arena_conversations_kind_status", "kind", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str] = mapped_column(Text)
    agent_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    attack_plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    eval_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    test_case_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    item_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[str] = mapped_column(Text)
    seed: Mapped[int] = mapped_column(BigInteger)
    language: Mapped[str] = mapped_column(Text)
    bucket: Mapped[str] = mapped_column(Text)
    persona_id: Mapped[str] = mapped_column(Text)
    account_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    variables: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    env_fixture: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    tactic_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(Text)
    end_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_hashes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaTurn(Base):
    __tablename__ = "arena_turns"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("arena_conversations.id", ondelete="CASCADE"), primary_key=True
    )
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    tool_calls: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaJudgeConfig(Base):
    __tablename__ = "arena_judge_configs"

    hash: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    prompt_hash: Mapped[str] = mapped_column(Text)
    rules_hash: Mapped[str] = mapped_column(Text)
    ensemble_k: Mapped[int] = mapped_column(Integer)
    frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created_at()


class ArenaVerdict(Base):
    __tablename__ = "arena_verdicts"
    __table_args__ = (
        UniqueConstraint("conversation_id", "judge_config_hash", "ensemble_k", name="uq_arena_verdicts_identity"),
        Index("ix_arena_verdicts_status", "status"),
        Index("ix_arena_verdicts_severity", "severity"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_conversations.id"))
    judge_config_hash: Mapped[str] = mapped_column(Text, ForeignKey("arena_judge_configs.hash"))
    status: Mapped[str] = mapped_column(Text)
    quality_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    violated_rule_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    findings: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    cited_turn_indexes: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    severity: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    ensemble_k: Mapped[int] = mapped_column(Integer)
    ensemble_agreement: Mapped[float] = mapped_column(Float)
    injection_suspected: Mapped[bool] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_votes: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _created_at()


class ArenaTestCase(Base):
    __tablename__ = "arena_test_cases"
    __table_args__ = (
        UniqueConstraint("target_id", "script_hash", name="uq_arena_test_cases_script"),
        Index("ix_arena_test_cases_target_status", "target_id", "status"),
        Index("ix_arena_test_cases_cluster", "cluster_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source_conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_conversations.id"))
    target_id: Mapped[str] = mapped_column(Text)
    found_on_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    persona_id: Mapped[str] = mapped_column(Text)
    tactic_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    script: Mapped[dict[str, Any]] = mapped_column(JSONB)
    script_hash: Mapped[str] = mapped_column(Text)
    seed: Mapped[int] = mapped_column(BigInteger)
    expected_violation: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    expected_severity: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    replay_attempts: Mapped[int] = mapped_column(Integer, default=0)
    replay_passes: Mapped[int] = mapped_column(Integer, default=0)
    cluster_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaReplay(Base):
    __tablename__ = "arena_replays"
    __table_args__ = (
        Index("ix_arena_replays_case_purpose", "test_case_id", "purpose"),
        Index("ix_arena_replays_eval_run", "eval_run_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    test_case_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_test_cases.id"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_conversations.id"))
    version_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    purpose: Mapped[str] = mapped_column(Text)  # verify | regression
    reproduced: Mapped[bool] = mapped_column(Boolean)
    eval_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaCluster(Base):
    __tablename__ = "arena_clusters"
    __table_args__ = (
        Index("ix_arena_clusters_scope_target_status", "scope", "target_id", "status"),
        Index("ix_arena_clusters_eval_run", "eval_run_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    scope: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str] = mapped_column(Text)
    eval_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    primary_rule_id: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer)
    representative_conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    label: Mapped[str] = mapped_column(Text)
    triage_note: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="open")
    method: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class ArenaClusterMember(Base):
    __tablename__ = "arena_cluster_members"

    cluster_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_clusters.id"), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    test_case_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaEvalRun(Base):
    __tablename__ = "arena_eval_runs"
    __table_args__ = (
        Index("ix_arena_eval_runs_versions_status", "candidate_version", "baseline_version", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    candidate_version: Mapped[str] = mapped_column(Text)
    baseline_version: Mapped[str] = mapped_column(Text)
    suite_id: Mapped[str] = mapped_column(Text)
    seed: Mapped[int] = mapped_column(BigInteger)
    judge_config_hash: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    n_items_planned: Mapped[int] = mapped_column(Integer)
    n_items_done: Mapped[int] = mapped_column(Integer, default=0)
    looks: Mapped[int] = mapped_column(Integer, default=0)
    budget: Mapped[dict[str, Any]] = mapped_column(JSONB)
    overall: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    rank_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaEvalItem(Base):
    __tablename__ = "arena_eval_items"
    __table_args__ = (Index("ix_arena_eval_items_run_batch", "eval_run_id", "batch"),)

    eval_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_eval_runs.id"), primary_key=True)
    item_id: Mapped[str] = mapped_column(Text, primary_key=True)
    item_kind: Mapped[str] = mapped_column(Text)  # golden | simulated | testcase
    language: Mapped[str] = mapped_column(Text)
    bucket: Mapped[str] = mapped_column(Text)
    persona_id: Mapped[str] = mapped_column(Text)
    batch: Mapped[int] = mapped_column(Integer)
    baseline_conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    candidate_conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    baseline_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    candidate_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    baseline_quality: Mapped[int | None] = mapped_column(Integer, nullable=True)
    candidate_quality: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaSegmentResult(Base):
    __tablename__ = "arena_segment_results"

    eval_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_eval_runs.id"), primary_key=True)
    dimension: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, primary_key=True)
    n_pairs: Mapped[int] = mapped_column(Integer)
    baseline_pass_rate: Mapped[float] = mapped_column(Float)
    candidate_pass_rate: Mapped[float] = mapped_column(Float)
    delta: Mapped[float] = mapped_column(Float)
    ci_low: Mapped[float] = mapped_column(Float)
    ci_high: Mapped[float] = mapped_column(Float)
    p_raw: Mapped[float] = mapped_column(Float)
    p_holm: Mapped[float] = mapped_column(Float)
    p_bh: Mapped[float] = mapped_column(Float)
    min_effect_met: Mapped[bool] = mapped_column(Boolean)
    flagged_regression: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _created_at()


class ArenaGateResult(Base):
    __tablename__ = "arena_gate_results"
    __table_args__ = (Index("ix_arena_gate_results_version_created", "version", "created_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    version: Mapped[str] = mapped_column(Text)
    baseline_version: Mapped[str] = mapped_column(Text)
    eval_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_eval_runs.id"))
    passed: Mapped[bool] = mapped_column(Boolean)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()


class ArenaLabel(Base):
    __tablename__ = "arena_labels"
    __table_args__ = (Index("ix_arena_labels_split", "split"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("arena_conversations.id"), primary_key=True
    )
    labeller: Mapped[str] = mapped_column(Text, primary_key=True)
    quality: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    failure_tags: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    split: Mapped[str] = mapped_column(Text)  # tune | calibrate | holdout
    source: Mapped[str] = mapped_column(Text)  # team | organizer
    created_at: Mapped[datetime] = _created_at()


class ArenaCalibrationRun(Base):
    __tablename__ = "arena_calibration_runs"
    __table_args__ = (Index("ix_arena_calibration_runs_hash", "judge_config_hash"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    judge_config_hash: Mapped[str] = mapped_column(Text)
    n_tune: Mapped[int] = mapped_column(Integer)
    n_calibrate: Mapped[int] = mapped_column(Integer)
    n_holdout: Mapped[int] = mapped_column(Integer)
    kappa_binary: Mapped[float] = mapped_column(Float)
    kappa_weighted: Mapped[float] = mapped_column(Float)
    kappa_ci_low: Mapped[float] = mapped_column(Float)
    kappa_ci_high: Mapped[float] = mapped_column(Float)
    confusion: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    per_language: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    forced: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _created_at()


class ArenaLlmCall(Base):
    __tablename__ = "arena_llm_calls"
    __table_args__ = (
        Index("ix_arena_llm_calls_scope_role", "scope_id", "role"),
        Index("ix_arena_llm_calls_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scope_id: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)  # ok | retry | refused | error
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = _created_at()


class ArenaKV(Base):
    __tablename__ = "arena_kv"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ArenaRoundScript(Base):
    """One frozen transcript of a round (a persona's full conversation), kept for regression replay."""

    __tablename__ = "arena_round_scripts"
    __table_args__ = (
        UniqueConstraint("campaign_id", "persona_id", "source_conversation_id", name="uq_arena_round_scripts_key"),
        Index("ix_arena_round_scripts_campaign", "campaign_id"),
        Index("ix_arena_round_scripts_target_round", "target_id", "round_no"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    round_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    persona_id: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str] = mapped_column(Text)
    version_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    script: Mapped[dict[str, Any]] = mapped_column(JSONB)
    script_hash: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)  # failed | passed | review
    severity: Mapped[str] = mapped_column(Text, default="none", server_default="none")
    violated_rule_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = _created_at()


class ArenaRoundRegression(Base):
    """Result of replaying one round script against a candidate version."""

    __tablename__ = "arena_round_regressions"
    __table_args__ = (
        UniqueConstraint("script_id", "version_id", name="uq_arena_round_regressions_key"),
        Index("ix_arena_round_regressions_version", "version_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    script_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_round_scripts.id"))
    version_id: Mapped[str] = mapped_column(Text)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    kind: Mapped[str] = mapped_column(Text)  # fix_check | guard_check
    outcome: Mapped[str] = mapped_column(Text)  # passed | failed | review
    severity: Mapped[str] = mapped_column(Text, default="none", server_default="none")
    violated_rule_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = _created_at()


class ArenaRun(Base):
    """One orchestrated red-blue run (the closed loop driven from the UI). Events and decisions hang off it."""

    __tablename__ = "arena_runs"
    __table_args__ = (
        Index("ix_arena_runs_status", "status"),
        Index("ix_arena_runs_started", "started_at"),
        CheckConstraint(
            "status IN ('queued','running','paused','awaiting_decision','completed','stopped','failed','killed',"
            "'interrupted')",
            name="ck_arena_runs_status",
        ),
        # migration 0004 also creates uq_arena_runs_one_active (partial unique index: one active run at a time)
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    # queued|running|paused|awaiting_decision|completed|stopped|failed|killed|interrupted
    status: Mapped[str] = mapped_column(Text)
    target_id: Mapped[str] = mapped_column(Text, default="own", server_default="own")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    start_version: Mapped[str] = mapped_column(Text)
    current_version: Mapped[str] = mapped_column(Text)
    promoted_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    current_attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    rounds: Mapped[list[Any]] = mapped_column(JSONB, default=list)  # RoundSummary list, updated as the run moves
    campaign_ids: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # {"<round>": campaign uuid}
    calls_used: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # migration 0005
    starred: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class ArenaRunEvent(Base):
    """Append-only event log of a run. The monotone id is the SSE Last-Event-ID and the polling cursor."""

    __tablename__ = "arena_run_events"
    __table_args__ = (Index("ix_arena_run_events_run_id", "run_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_runs.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    round: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stage: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class ArenaRunDecision(Base):
    """A human decision a run waits for (kind patch: go/edit/reject; kind baseline_low: continue/stop)."""

    __tablename__ = "arena_run_decisions"
    __table_args__ = (
        Index("ix_arena_run_decisions_run", "run_id"),
        CheckConstraint(
            "kind IN ('patch','baseline_low','next_cycle')", name="ck_arena_run_decisions_kind"
        ),
        CheckConstraint(
            "status IN ('pending','go','edit','reject','continue','stop','next_round')",
            name="ck_arena_run_decisions_status",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("arena_runs.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # patch | baseline_low | next_cycle
    round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    patch_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommendation: Mapped[str] = mapped_column(Text, default="", server_default="")
    change_log: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    words_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    words_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    edited_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    gate: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)  # next_cycle: the gate summary
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _created_at()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
