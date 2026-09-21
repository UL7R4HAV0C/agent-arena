"""App-wide settings, loaded from environment variables and .env."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_file=".env" resolves relative to the process's current working
    # directory, not this file's location. Works today since every documented
    # command runs from /app inside the container; would need to be resolved
    # relative to this package if that assumption ever changes.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    agent_llm_model: str = "gemini-3.1-flash"
    # Passed straight through to ChatGoogleGenerativeAI, which already retries
    # transient errors with exponential backoff via the underlying Google GenAI
    # SDK — this just makes that count visible/tunable instead of relying on
    # the library's hidden default (also 6).
    agent_llm_max_retries: int = 6
    agent_embedding_model: str = "models/text-embedding-004"
    database_url: str = "postgresql+psycopg://agentbase:agentbase@postgres:5432/agentbase_dev"
    chroma_persist_dir: str = "./chroma_data"
    mlflow_tracking_uri: str = "http://mlflow:5000"


settings = Settings()
