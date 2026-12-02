"""Configurações lidas do .env (spec, seção 6.1)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings

# Tabela 6.1 da spec, menos POSTGRES_PASSWORD (lida pelo container do banco).
SPEC_6_1 = {
    "database_url": "postgresql+asyncpg://app:app@127.0.0.1:5433/app",
    "app_origin": "http://localhost:5040",
    "cookie_secure": True,
    "auth_session_ttl_h": 12,
    "login_max_failures": 5,
    "login_lockout_min": 15,
    "upload_dir": Path("/data"),
    "upload_max_bytes": 52_428_800,
    "user_quota_bytes": 524_288_000,
    "avatar_max_bytes": 2_097_152,
    "pdf_extract_timeout_s": 60,
    "pdf_extract_memory_mb": 1024,
    "pdf_min_text_chars": 100,
    "pdf_extract_max_concurrency": 2,
    "pdf_extract_queue_timeout_s": 30,
    "pdf_text_max_chars": 1_000_000,
    "llm_base_url": "https://api.deepinfra.com/v1/openai",
    "llm_api_key": "",
    "llm_model": "Qwen/Qwen3.8-27B",
    "llm_extra_body": {"reasoning_effort": "none"},
    "llm_timeout_s": 60,
    "llm_max_retries": 2,
    "llm_temperature": 0.3,
    "llm_max_concurrency": 8,
    "summary_direct_max_tokens": 60_000,
    "summary_chunk_tokens": 30_000,
    "summary_doc_max_tokens": 240_000,
    "summary_multi_max_docs": 10,
    "summary_job_timeout_s": 180,
    "summary_max_active_per_user": 3,
    "summary_daily_limit": 50,
    "llm_daily_token_budget": 5_000_000,
}

# Variáveis do chat que saíram (6.1, último parágrafo).
REMOVED = [
    "session_ttl_min",
    "session_max",
    "history_window",
    "message_max_chars",
    "llm_total_timeout_s",
    "llm_max_tokens",
]


@pytest.fixture(autouse=True)
def ambiente_limpo(monkeypatch):
    for name in [*SPEC_6_1, *REMOVED]:
        monkeypatch.delenv(name.upper(), raising=False)


def test_padroes_sao_os_da_tabela_6_1():
    settings = Settings(_env_file=None)

    assert settings.model_dump() == SPEC_6_1


@pytest.mark.parametrize("name", REMOVED)
def test_variaveis_do_chat_sairam(name):
    assert name not in Settings.model_fields


def test_ambiente_tem_prioridade(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://app:x@db:5432/app")
    monkeypatch.setenv("APP_ORIGIN", "https://fundos.dev.br")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("LLM_EXTRA_BODY", "{}")
    monkeypatch.setenv("SUMMARY_DIRECT_MAX_TOKENS", "30000")

    settings = Settings(_env_file=None)

    assert settings.database_url == "postgresql+asyncpg://app:x@db:5432/app"
    assert settings.app_origin == "https://fundos.dev.br"
    assert settings.cookie_secure is False
    assert settings.llm_extra_body == {}
    assert settings.summary_direct_max_tokens == 30_000


def test_le_o_arquivo_env(tmp_path):
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=chave-do-arquivo\nAUTH_SESSION_TTL_H=2\n", encoding="utf-8")

    settings = Settings(_env_file=env)

    assert settings.llm_api_key == "chave-do-arquivo"
    assert settings.auth_session_ttl_s == 7200


def test_variaveis_desconhecidas_sao_ignoradas(tmp_path):
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=secreta\nSESSION_TTL_MIN=30\n", encoding="utf-8")

    Settings(_env_file=env)  # não levanta


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUTH_SESSION_TTL_H", "0"),
        ("UPLOAD_MAX_BYTES", "-1"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_MAX_CONCURRENCY", "0"),
        ("SUMMARY_MULTI_MAX_DOCS", "1"),
        ("LLM_TEMPERATURE", "-0.1"),
    ],
)
def test_valores_invalidos_sao_recusados(monkeypatch, name, value):
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
