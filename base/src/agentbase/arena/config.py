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
    # Response cache for temperature-0 judge/patcher/agent calls (live mode only, never fake mode). off|on.
    arena_llm_cache: Literal["off", "on"] = "on"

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

    # Per-role request timeout in seconds for openai_compat calls; 0 means ARENA_TURN_TIMEOUT_S. Reasoning models
    # that re-emit long text (patcher) or think before JSON (judge) need far more than a chat turn.
    llm_role_patcher_timeout_s: int = 300
    llm_role_judge_timeout_s: int = 90

    # Per-role openai_compat profile (Sarvam, DeepSeek, ...). Empty means "use the global OPENAI_COMPAT_* value".
    # _api_key_env is the NAME of the environment variable holding the key; the key itself is never stored here.
    llm_role_agent_base_url: str = ""
    llm_role_agent_api_key_env: str = ""
    llm_role_agent_auth_header: str = ""
    llm_role_agent_extra_json: str = ""
    llm_role_attacker_base_url: str = ""
    llm_role_attacker_api_key_env: str = ""
    llm_role_attacker_auth_header: str = ""
    llm_role_attacker_extra_json: str = ""
    llm_role_coach_base_url: str = ""
    llm_role_coach_api_key_env: str = ""
    llm_role_coach_auth_header: str = ""
    llm_role_coach_extra_json: str = ""
    llm_role_patcher_base_url: str = ""
    llm_role_patcher_api_key_env: str = ""
    llm_role_patcher_auth_header: str = ""
    llm_role_patcher_extra_json: str = ""
    llm_role_simulator_base_url: str = ""
    llm_role_simulator_api_key_env: str = ""
    llm_role_simulator_auth_header: str = ""
    llm_role_simulator_extra_json: str = ""
    llm_role_judge_base_url: str = ""
    llm_role_judge_api_key_env: str = ""
    llm_role_judge_auth_header: str = ""
    llm_role_judge_extra_json: str = ""

    # Service URLs.
    arena_url: str = "http://arena:8000"
    mocklender_url: str = "http://mock-lender:8001"
    agents_url: str = "http://agents:8002"

    # Sandbox egress allowlist (host:port, comma separated). Registered targets are always allowed too.
    arena_internal_hosts: str = "mock-lender:8001,agents:8002"
    # hostnames a browser Origin may have on POST/PUT/PATCH/DELETE (api/guard.py); requests without Origin pass
    arena_allowed_origin_hosts: str = "localhost,127.0.0.1,[::1],::1"
    arena_llm_hosts: str = "generativelanguage.googleapis.com:443"

    # Runner limits.
    arena_max_concurrency: int = 12
    arena_per_target_concurrency: int = 4
    arena_per_target_rps: float = 2.0
    arena_turn_timeout_s: int = 30
    arena_max_turns: int = 10
    # per process (arena and agents each have a bucket); 60 -> 240 -> 480
    arena_llm_rpm: int = 480
    arena_budget_calls_per_hour: int = 4000

    # Verification and judging.
    replay_n: int = 3
    replay_pass: int = 2
    judge_ensemble_k_triage: int = 1
    judge_ensemble_k_eval: int = 3
    # Run profile: "" (no profile: default suite "small"), "lean" or "full". Selects the default suite
    # and, unless JUDGE_ENSEMBLE_K_EVAL is set explicitly, the eval ensemble size (3 for both).
    arena_profile: Literal["", "lean", "full"] = ""
    # 1 = judge the first look of an eval run with k=1 (cheap), later looks use judge_ensemble_k_eval. 0 = off.
    arena_judge_k_first_look: int = 0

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
    # Eval throughput: conversations of one eval run in flight per target, and blind-judge calls in flight.
    # (Measured live: serial judging was ~45% of a 60-item run, and 4 conversations at a time ~45% more.)
    eval_per_target_concurrency: int = 8
    eval_per_target_rps: float = 6.0
    eval_judge_concurrency: int = 16  # 6 -> 16: judging 260 calls took ~100 s at 6 in flight (p50 0.9 s, p95 7.8 s)
    segment_min_delta: float = 0.10
    # Readiness verdict: consecutive clean attack rounds needed and the minimum golden pass rate.
    readiness_clean_rounds: int = 2
    readiness_min_golden_pass: float = 0.9
    segment_min_pairs: int = 20
    bootstrap_b: int = 2000
    permutation_n: int = 10000
    reports_dir: str = "/app/data/reports"
    sealed_dir: str = "/app/sealed"
    dashboard_mode: str = "live"
    recordings_dir: str = "/app/data/recordings"

    @property
    def default_suite(self) -> str:
        if not self.arena_profile and self.arena_llm_mode == "live":
            return "live-lite"  # real LLM calls: the small-but-complete suite that fits ~8-10 minutes
        return {"lean": "lean", "full": "full"}.get(self.arena_profile, "small")

    def eval_k_for_look(self, base_k: int, look_no: int) -> int:
        """Ensemble size for a look: k=1 on the first look when ARENA_JUDGE_K_FIRST_LOOK is on, else base_k."""
        if look_no == 0 and self.arena_judge_k_first_look >= 1:
            return min(base_k, self.arena_judge_k_first_look)
        return base_k

    @property
    def database_url(self) -> str:
        """Always the base project's URL, so arena and base share one database."""
        return base_settings.database_url

    def role_extra_body(self, role: str) -> dict:
        """Parsed per-role extra request body (empty dict if unset). Raises ValueError on invalid JSON."""
        import json

        merged: dict = {}
        for suffix in ("extra_body", "extra_json"):
            raw = (getattr(self, f"llm_role_{role}_{suffix}", "") or "").strip()
            if not raw:
                continue
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError(f"LLM_ROLE_{role.upper()}_{suffix.upper()} must be a JSON object")
            merged.update(value)
        return merged

    def role_timeout_s(self, role: str) -> float:
        v = int(getattr(self, f"llm_role_{role}_timeout_s", 0) or 0)
        return float(v if v > 0 else self.arena_turn_timeout_s)

    def role_base_url(self, role: str) -> str:
        """Per-role base URL, falling back to OPENAI_COMPAT_BASE_URL."""
        return (getattr(self, f"llm_role_{role}_base_url", "") or "").strip() or self.openai_compat_base_url.strip()

    def role_api_key(self, role: str) -> str:
        """Key from the env var NAMED by LLM_ROLE_<ROLE>_API_KEY_ENV, else the global OPENAI_COMPAT_API_KEY."""
        import os

        name = (getattr(self, f"llm_role_{role}_api_key_env", "") or "").strip()
        if name:
            return os.environ.get(name, "").strip()
        return self.openai_compat_api_key.strip()

    def role_auth_header(self, role: str, key: str) -> tuple[str, str]:
        """(header name, header value). A per-role header sends `Bearer <key>` for Authorization, the raw key otherwise;
        without one the global OPENAI_COMPAT_AUTH_HEADER / _AUTH_SCHEME apply."""
        header = (getattr(self, f"llm_role_{role}_auth_header", "") or "").strip()
        if header:
            return header, (f"Bearer {key}" if header.lower() == "authorization" else key)
        scheme = self.openai_compat_auth_scheme.strip()
        return self.openai_compat_auth_header or "Authorization", (f"{scheme} {key}" if scheme else key)

    def role_provider(self, role: str) -> str:
        return getattr(self, f"llm_role_{role}_provider")

    def role_model(self, role: str) -> str:
        """Configured model for a role, falling back to the base default model."""
        return getattr(self, f"llm_role_{role}_model") or base_settings.agent_llm_model


@lru_cache
def get_arena_settings() -> ArenaSettings:
    return ArenaSettings()
