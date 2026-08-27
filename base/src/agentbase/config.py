from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    agent_llm_model: str = "gemini-3.1-flash"
    agent_embedding_model: str = "models/text-embedding-004"
    database_url: str = "postgresql+psycopg://agentbase:agentbase@postgres:5432/agentbase_dev"
    chroma_persist_dir: str = "./chroma_data"


settings = Settings()
