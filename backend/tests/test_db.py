"""Banco: migração, restrições da seção 5 e o `get_db` da seção 6.2."""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import FastAPI
from sqlalchemy import CheckConstraint, func, inspect, select
from sqlalchemy.exc import IntegrityError

from app.db.models import (
    AuthSession,
    Base,
    Document,
    DocumentText,
    LLMCall,
    Summary,
    SummaryRequest,
    SummarySource,
    User,
)
from app.db.session import DbSession, create_session_factory
from app.errors import ApiError, register_error_handlers

from .conftest import http_client

TABLES = {
    "users",
    "auth_sessions",
    "documents",
    "document_texts",
    "summaries",
    "summary_sources",
    "summary_requests",
    "llm_calls",
}


# Migração


async def test_migracao_cria_todas_as_tabelas_da_secao_5(engine):
    async with engine.connect() as connection:
        names = await connection.run_sync(
            lambda sync: set(inspect(sync).get_table_names())
        )

    assert names == TABLES | {"alembic_version"}


async def test_migracao_e_igual_aos_modelos(engine):
    """Se alguém mudar `models.py` sem criar migração, este teste quebra."""
    async with engine.connect() as connection:
        diff = await connection.run_sync(
            lambda sync: compare_metadata(
                MigrationContext.configure(sync), Base.metadata
            )
        )

    assert diff == []


async def test_checks_do_banco_sao_os_dos_modelos(engine):
    """O `compare_metadata` do Alembic não compara CHECK: este teste cobre."""
    expected = {
        (table.name, constraint.name)
        for table in Base.metadata.sorted_tables
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    async with engine.connect() as connection:
        found = await connection.run_sync(
            lambda sync: {
                (table, check["name"])
                for table in TABLES
                for check in inspect(sync).get_check_constraints(table)
            }
        )

    assert found == expected
    assert ("users", "ck_users_username_lowercase") in found


async def test_indices_da_secao_5(engine):
    async with engine.connect() as connection:
        indexes = await connection.run_sync(
            lambda sync: {
                table: {
                    tuple(i["column_names"]): i.get("column_sorting", {})
                    for i in inspect(sync).get_indexes(table)
                }
                for table in TABLES
            }
        )

    assert ("user_id",) in indexes["auth_sessions"]
    assert ("user_id", "status") in indexes["summaries"]
    assert ("document_id",) in indexes["summary_sources"]
    assert ("user_id", "created_at") in indexes["summary_requests"]
    assert ("created_at",) in indexes["llm_calls"]
    # Listagens do mais novo para o mais antigo: (user_id, created_at DESC).
    for table in ("documents", "summaries"):
        sorting = indexes[table][("user_id", "created_at")]
        assert sorting == {"created_at": ("desc",)}, table


# Restrições


async def test_username_e_email_sao_unicos(make_user, db):
    await make_user("maria", email="maria@example.com")

    db.add(User(full_name="Outra", username="maria", email="x@example.com", password_hash="h"))
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()

    db.add(User(full_name="Outra", username="outra", email="maria@example.com", password_hash="h"))
    with pytest.raises(IntegrityError):
        await db.commit()


@pytest.mark.parametrize(
    ("username", "email"), [("Maria", "maria@example.com"), ("maria", "Maria@Example.com")]
)
async def test_banco_recusa_username_ou_email_com_maiusculas(db, username, email):
    db.add(User(full_name="Maria", username=username, email=email, password_hash="h"))

    with pytest.raises(IntegrityError, match="lowercase"):
        await db.commit()


async def _summary(db, user, *, kind="single", status="pending", **fields) -> Summary:
    summary = Summary(
        user_id=user.id,
        kind=kind,
        status=status,
        model="Qwen/Qwen3.8-27B",
        prompt_version="v1",
        **fields,
    )
    db.add(summary)
    await db.flush()
    return summary


@pytest.mark.parametrize(
    "fields",
    [{"kind": "triplo"}, {"status": "cancelado"}, {"strategy": "resumao"}],
)
async def test_valores_de_kind_status_e_strategy_sao_checados(make_user, db, fields):
    user = await make_user()

    with pytest.raises(IntegrityError):
        await _summary(db, user, **fields)


async def test_padroes_do_resumo(make_user, db):
    summary = await _summary(db, await make_user())
    await db.commit()
    await db.refresh(summary)

    assert summary.llm_calls == 0
    assert summary.prompt_tokens == 0
    assert summary.completion_tokens == 0
    assert summary.is_child is False
    assert summary.strategy is None


def _document(user, name="relatorio.pdf") -> Document:
    return Document(
        user_id=user.id,
        original_name=name,
        storage_path=f"{user.id}/x.pdf",
        size_bytes=1024,
        sha256="0" * 64,
        page_count=2,
        text_chars=500,
        has_text=True,
    )


async def test_excluir_documento_mantem_o_resumo_com_o_nome(make_user, db):
    user = await make_user()
    document = _document(user)
    db.add(document)
    await db.flush()
    db.add(DocumentText(document_id=document.id, pages=["página 1", "página 2"]))
    summary = await _summary(db, user, status="done")
    db.add(SummarySource(summary_id=summary.id, position=0, document_id=document.id, document_name="relatorio.pdf"))
    await db.commit()

    await db.delete(document)
    await db.commit()

    source = await db.scalar(select(SummarySource))
    assert source.document_id is None
    assert source.document_name == "relatorio.pdf"
    assert await db.scalar(select(func.count()).select_from(DocumentText)) == 0
    assert await db.get(Summary, summary.id) is not None


async def test_texto_das_paginas_volta_como_lista(make_user, db):
    user = await make_user()
    document = _document(user)
    db.add(document)
    await db.flush()
    db.add(DocumentText(document_id=document.id, pages=["Olá, página 1", ""]))
    await db.commit()
    db.expunge_all()

    stored = await db.get(DocumentText, document.id)
    assert stored.pages == ["Olá, página 1", ""]


async def test_excluir_usuario_apaga_tudo_dele_em_cascata(make_user, db, clock):
    user = await make_user()
    other = await make_user()
    document = _document(user)
    db.add(document)
    await db.flush()
    summary = await _summary(db, user)
    db.add_all(
        [
            DocumentText(document_id=document.id, pages=["x"]),
            SummarySource(summary_id=summary.id, position=0, document_id=document.id, document_name="x"),
            SummaryRequest(user_id=user.id),
            LLMCall(user_id=user.id, prompt_tokens=1, completion_tokens=1),
            AuthSession(user_id=user.id, token_hash="a" * 64, expires_at=clock()),
            AuthSession(user_id=other.id, token_hash="b" * 64, expires_at=clock()),
        ]
    )
    await db.commit()

    await db.delete(user)
    await db.commit()

    for model in (Document, DocumentText, Summary, SummarySource, SummaryRequest, LLMCall):
        assert await db.scalar(select(func.count()).select_from(model)) == 0, model
    remaining = await db.scalars(select(AuthSession.user_id))
    assert list(remaining) == [other.id]


async def test_fonte_do_resumo_tem_chave_resumo_e_posicao(make_user, db):
    summary = await _summary(db, await make_user(), kind="multi")
    db.add(SummarySource(summary_id=summary.id, position=0, document_name="a.pdf"))
    db.add(SummarySource(summary_id=summary.id, position=0, document_name="b.pdf"))

    with pytest.raises(IntegrityError):
        await db.commit()


# get_db: commit no fim da rota, rollback em exceção (6.2)


def _app_with_db_routes(engine) -> FastAPI:
    app = FastAPI()
    app.state.db_sessions = create_session_factory(engine)
    register_error_handlers(app)

    def new_user(username: str) -> User:
        return User(full_name="Teste", username=username, email=f"{username}@x.com", password_hash="h")

    @app.post("/grava/{username}")
    async def grava(username: str, db: DbSession):
        db.add(new_user(username))
        return {"ok": True}

    @app.post("/grava-e-falha/{username}")
    async def grava_e_falha(username: str, db: DbSession):
        db.add(new_user(username))
        await db.flush()
        raise ApiError("document_not_found")

    return app


async def _usernames(db) -> list[str]:
    db.expire_all()
    return sorted(await db.scalars(select(User.username)))


async def test_get_db_faz_commit_no_fim_da_rota(engine, db):
    async with http_client(_app_with_db_routes(engine)) as client:
        response = await client.post("/grava/ana")

    assert response.status_code == 200
    assert await _usernames(db) == ["ana"]


async def test_get_db_faz_rollback_quando_a_rota_levanta(engine, db):
    async with http_client(_app_with_db_routes(engine)) as client:
        response = await client.post("/grava-e-falha/ana")

    assert response.status_code == 404
    assert await _usernames(db) == []


async def test_falha_no_commit_vira_erro_e_nao_200(engine, make_user, db):
    """Achado 32: com o `Depends` padrão, o commit rodaria depois da resposta
    pronta, e o cliente receberia 200 de uma gravação que não aconteceu."""
    await make_user("ana")

    async with http_client(_app_with_db_routes(engine)) as client:
        response = await client.post("/grava/ana")  # username repetido no commit

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert await _usernames(db) == ["ana"]
