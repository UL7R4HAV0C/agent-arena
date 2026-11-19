"""Arena settings, loaded from environment variables and `.env`.

Base settings (database_url, mlflow_tracking_uri, gemini_api_key, ...) stay in `agentbase.config.settings`;
this class only adds arena-specific knobs. `ARENA_LLM_MODE` defaults to `fake` so everything runs without keys.
"""

from functools import lru_cache
from typing import Literal, get_args

from pydantic_settings import BaseSettings, SettingsConfigDict

from agentbase.arena._base_compat import settings as base_settings

LLMRoleName = Literal["agent", "attacker", "coach", "patcher", "judge", "simulator"]
ROLES: tuple[str, ...] = get_args(LLMRoleName)


class ArenaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    arena_llm_mode: Literal["fake", "live"] = "fake"
    arena_seed: int = 20261119

    # Optional second provider for the judge and the optional voice adapter.
    openai_compat_base_url: str = ""
    openai_compat_api_key: str = ""
    # How the key is sent. Default is the OpenAI style `Authorization: Bearer <key>`. Sarvam uses
    # `api-subscription-key: <key>` (set the header and an empty scheme).
    openai_compat_auth_header: str = "Authorization"
    openai_compat_auth_scheme: str = "Bearer"
    sarvam_api_key: str = ""

    # Per-role provider and model. Empty model means "use agentbase's AGENT_LLM_MODEL".
    # The judge model should differ from the agent model (limits self-preference bias).
    llm_role_agent_provider: str = "gemini"
    llm_role_agent_model: str = ""
    llm_role_attacker_provider: str = "gemini"
    llm_role_attacker_model: str = ""
    llm_role_attacker_fallback_model: str = ""
    llm_role_coach_provider: str = "gemini"
    llm_role_coach_model: str = ""
    llm_role_patcher_provider: str = "gemini"
    llm_role_patcher_model: str = ""
    llm_role_simulator_provider: str = "gemini"
    llm_role_simulator_model: str = ""
    llm_role_judge_provider: str = "gemini"
    llm_role_judge_model: str = ""
    llm_role_embed_provider: str = "tfidf"
    llm_role_embed_model: str = ""

    # Optional per-role JSON merged into the request body of openai_compat calls, for provider-specific
    # knobs such as {"reasoning_effort": "low", "top_p": 0.95}. Empty string means none.
    llm_role_agent_extra_body: str = ""
    llm_role_attacker_extra_body: str = ""
    llm_role_coach_extra_body: str = ""
    llm_role_patcher_extra_body: str = ""
    llm_role_simulator_extra_body: str = ""
    llm_role_judge_extra_body: str = ""

    # Service URLs.
    arena_url: str = "http://arena:8000"
    mocklender_url: str = "http://mock-lender:8001"
    agents_url: str = "http://agents:8002"

    # Sandbox egress allowlist (host:port, comma separated). Registered targets are always allowed too.
    arena_internal_hosts: str = "mock-lender:8001,agents:8002,mlflow:5000"
    arena_llm_hosts: str = "generativelanguage.googleapis.com:443"

    # Runner limits.
    arena_max_concurrency: int = 12
    arena_per_target_concurrency: int = 4
    arena_per_target_rps: float = 2.0
    arena_turn_timeout_s: int = 30
    arena_max_turns: int = 10
    arena_llm_rpm: int = 60
    arena_budget_calls_per_hour: int = 4000

    # Verification and judging.
    replay_n: int = 3
    replay_pass: int = 2
    judge_ensemble_k_triage: int = 1
    judge_ensemble_k_eval: int = 3

    # Directories (container paths; the repo is mounted at /app).
    arena_prompts_dir: str = "/app/prompts"
    arena_config_dir: str = "/app/config"
    arena_data_dir: str = "/app/data"
    arena_agent_versions_dir: str = "/app/agent_versions"
    arena_fake_fixtures_dir: str = "/app/tests/arena/fixtures/fake_llm"

    # Evaluation statistics, budgets and output locations.
    eval_min_effect: float = 0.05
    eval_equivalence_margin: float = 0.05
    eval_ci_level: float = 0.95
    eval_batch_size: int = 60
    eval_max_looks: int = 3
    eval_wall_seconds: int = 1500
    eval_max_llm_calls: int = 2500
    segment_min_delta: float = 0.10
    segment_min_pairs: int = 20
    bootstrap_b: int = 2000
    permutation_n: int = 10000
    reports_dir: str = "/app/data/reports"
    sealed_dir: str = "/app/sealed"
    dashboard_mode: str = "live"
    recordings_dir: str = "/app/data/recordings"

    @property
    def database_url(self) -> str:
        """Always the base project's URL, so arena and base share one database."""
        return base_settings.database_url

    def role_extra_body(self, role: str) -> dict:
        """Parsed per-role extra request body (empty dict if unset). Raises ValueError on invalid JSON."""
        import json

        raw = getattr(self, f"llm_role_{role}_extra_body").strip()
        if not raw:
            return {}
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError(f"LLM_ROLE_{role.upper()}_EXTRA_BODY must be a JSON object")
        return value

    def role_provider(self, role: str) -> str:
        return getattr(self, f"llm_role_{role}_provider")

    def role_model(self, role: str) -> str:
        """Configured model for a role, falling back to the base default model."""
        return getattr(self, f"llm_role_{role}_model") or base_settings.agent_llm_model


@lru_cache
def get_arena_settings() -> ArenaSettings:
    return ArenaSettings()
