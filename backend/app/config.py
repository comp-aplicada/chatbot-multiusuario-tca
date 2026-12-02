"""Configurações da aplicação, lidas do .env (spec do projeto final, seção 6.1).

O .env fica na raiz do repositório (o mesmo que o Docker Compose usa) e nunca
é versionado; o modelo é o `.env.example`. Variáveis de ambiente têm prioridade
sobre o arquivo. `POSTGRES_PASSWORD` também fica no .env, mas quem lê é o
container `db`: a API só usa a `DATABASE_URL`.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"

MIB = 1024 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT_ENV, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Banco
    # O padrão é o Postgres local do README; em produção vem do .env.
    database_url: str = "postgresql+asyncpg://app:app@127.0.0.1:5433/app"

    # Autenticação (seção 6.3)
    # Origem aceita no CSRF. Local: o Vite serve o front na 5040.
    app_origin: str = "http://localhost:5040"
    cookie_secure: bool = True
    auth_session_ttl_h: float = Field(default=12, gt=0)
    login_max_failures: int = Field(default=5, gt=0)
    login_lockout_min: float = Field(default=15, gt=0)

    # Arquivos (seções 6.4 e 6.5)
    upload_dir: Path = Path("/data")
    upload_max_bytes: int = Field(default=50 * MIB, gt=0)
    user_quota_bytes: int = Field(default=500 * MIB, gt=0)
    avatar_max_bytes: int = Field(default=2 * MIB, gt=0)

    # Extração de texto do PDF (seção 6.5)
    pdf_extract_timeout_s: float = Field(default=60, gt=0)
    pdf_extract_memory_mb: int = Field(default=1024, ge=0)
    pdf_min_text_chars: int = Field(default=100, ge=0)
    pdf_extract_max_concurrency: int = Field(default=2, gt=0)
    pdf_extract_queue_timeout_s: float = Field(default=30, gt=0)
    pdf_text_max_chars: int = Field(default=1_000_000, gt=0)

    # Provedor do LLM (API compatível com a OpenAI)
    llm_base_url: str = "https://api.deepinfra.com/v1/openai"
    llm_api_key: str = ""
    llm_model: str = "Qwen/Qwen3.8-27B"
    # JSON repassado como extra_body. O padrão desliga o raciocínio do Qwen3.8
    # (achado 7); use {} só para um modelo que não aceite o parâmetro.
    llm_extra_body: dict[str, Any] = Field(
        default_factory=lambda: {"reasoning_effort": "none"}
    )
    llm_timeout_s: float = Field(default=60, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)
    llm_temperature: float = Field(default=0.3, ge=0)
    llm_max_concurrency: int = Field(default=8, gt=0)

    # Resumos (seção 6.6)
    summary_direct_max_tokens: int = Field(default=60_000, gt=0)
    summary_chunk_tokens: int = Field(default=30_000, gt=0)
    summary_doc_max_tokens: int = Field(default=240_000, gt=0)
    summary_multi_max_docs: int = Field(default=10, ge=2)
    summary_job_timeout_s: float = Field(default=180, gt=0)
    summary_max_active_per_user: int = Field(default=3, gt=0)
    summary_daily_limit: int = Field(default=50, gt=0)
    llm_daily_token_budget: int = Field(default=5_000_000, gt=0)

    @property
    def auth_session_ttl_s(self) -> int:
        """Validade da sessão em segundos, para o `Max-Age` do cookie."""
        return round(self.auth_session_ttl_h * 3600)


@lru_cache
def get_settings() -> Settings:
    return Settings()
