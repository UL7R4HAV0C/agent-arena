import pytest

from agentbase.arena.config import ROLES, ArenaSettings, get_arena_settings


@pytest.fixture(autouse=True)
def _clear_cache():
    get_arena_settings.cache_clear()
    yield
    get_arena_settings.cache_clear()


def test_defaults_are_fake_mode_and_published_seed():
    s = ArenaSettings(_env_file=None)
    assert s.arena_llm_mode == "fake"
    assert s.arena_seed == 20261119
    assert s.replay_n == 3 and s.replay_pass == 2
    assert s.arena_max_turns == 10


def test_database_url_comes_from_base_settings():
    from agentbase.config import settings as base_settings

    assert ArenaSettings(_env_file=None).database_url == base_settings.database_url


def test_role_model_falls_back_to_base_default_and_can_be_overridden(monkeypatch):
    from agentbase.config import settings as base_settings

    s = ArenaSettings(_env_file=None)
    for role in ROLES:
        assert s.role_model(role) == base_settings.agent_llm_model
        assert s.role_provider(role) == "gemini"

    monkeypatch.setenv("LLM_ROLE_JUDGE_MODEL", "judge-model-x")
    monkeypatch.setenv("LLM_ROLE_JUDGE_PROVIDER", "openai_compat")
    s2 = ArenaSettings(_env_file=None)
    assert s2.role_model("judge") == "judge-model-x"
    assert s2.role_provider("judge") == "openai_compat"
    assert s2.role_model("agent") == base_settings.agent_llm_model


def test_invalid_mode_is_rejected(monkeypatch):
    monkeypatch.setenv("ARENA_LLM_MODE", "turbo")
    with pytest.raises(ValueError):
        ArenaSettings(_env_file=None)


def test_openai_compat_auth_defaults_and_sarvam_style_override(monkeypatch):
    s = ArenaSettings(_env_file=None)
    assert (s.openai_compat_auth_header, s.openai_compat_auth_scheme) == ("Authorization", "Bearer")
    monkeypatch.setenv("OPENAI_COMPAT_AUTH_HEADER", "api-subscription-key")
    monkeypatch.setenv("OPENAI_COMPAT_AUTH_SCHEME", "")
    s2 = ArenaSettings(_env_file=None)
    assert (s2.openai_compat_auth_header, s2.openai_compat_auth_scheme) == ("api-subscription-key", "")


def test_role_extra_body_parses_json_and_rejects_bad_values(monkeypatch):
    assert ArenaSettings(_env_file=None).role_extra_body("judge") == {}
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_BODY", '{"reasoning_effort": "low", "top_p": 0.95}')
    assert ArenaSettings(_env_file=None).role_extra_body("judge") == {"reasoning_effort": "low", "top_p": 0.95}
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_BODY", "[1, 2]")
    with pytest.raises(ValueError):
        ArenaSettings(_env_file=None).role_extra_body("judge")
    monkeypatch.setenv("LLM_ROLE_JUDGE_EXTRA_BODY", "{not json")
    with pytest.raises(ValueError):
        ArenaSettings(_env_file=None).role_extra_body("judge")
