"""Stub da API do projeto final: contrato das rotas da seção 7 (issue #57).

Os testes exercitam o mesmo caminho que o front faz no navegador: cookie de
sessão, upload, resumo que fica pronto sozinho e os erros do contrato.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest

from stub.main import create_app
from stub.pdf import build_pdf
from stub.state import DEMO_PASSWORD, DEMO_USERNAME, MODEL

ORIGEM = "http://test"

PDF = build_pdf("Documento de teste", [["Primeira página."], ["Segunda página."]])
PNG = bytes.fromhex("89504e470d0a1a0a") + b"resto da imagem"


@asynccontextmanager
async def running_stub(**kwargs) -> AsyncIterator[httpx.AsyncClient]:
    """Sobe o stub com os atrasos do resumo encurtados para o teste."""
    app = create_app(
        processing_delay_s=kwargs.pop("processing_delay_s", 0.01),
        completion_delay_s=kwargs.pop("completion_delay_s", 0.02),
        **kwargs,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url=ORIGEM, headers={"Origin": ORIGEM}
        ) as client:
            yield client


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    async with running_stub() as client:
        yield client


@pytest.fixture
async def logado(api: httpx.AsyncClient) -> httpx.AsyncClient:
    response = await api.post(
        "/api/auth/login", json={"login": DEMO_USERNAME, "password": DEMO_PASSWORD}
    )
    assert response.status_code == 200
    return api


def erro(response: httpx.Response) -> dict:
    return response.json()["error"]


async def envia_pdf(
    api: httpx.AsyncClient, nome: str = "contrato.pdf", data: bytes = PDF
) -> dict:
    response = await api.post(
        "/api/documents", files={"file": (nome, data, "application/pdf")}
    )
    assert response.status_code == 201, response.text
    return response.json()["document"]


async def espera_status(api: httpx.AsyncClient, summary_id: str, status: str) -> dict:
    """Consulta o resumo até ele chegar ao status esperado, como o front faz."""
    for _ in range(200):
        response = await api.get(f"/api/summaries/{summary_id}")
        assert response.status_code == 200
        summary = response.json()["summary"]
        if summary["status"] == status:
            return summary
        await asyncio.sleep(0.01)
    raise AssertionError(f"o resumo não chegou a {status}: {summary['status']}")


# Saúde e Swagger


async def test_health_responde_ok_com_o_modelo(api):
    response = await api.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "model": MODEL}


async def test_swagger_e_openapi_estao_no_ar(api):
    assert (await api.get("/api/docs")).status_code == 200

    schema = (await api.get("/api/openapi.json")).json()

    assert "/api/summaries/{summary_id}" in schema["paths"]
    # O 422 do contrato tem code e message, não o "detail" do FastAPI.
    assert "HTTPValidationError" not in schema["components"]["schemas"]


async def test_rota_inexistente_usa_o_formato_de_erro_do_contrato(api):
    response = await api.get("/api/nao-existe")

    assert response.status_code == 404
    assert erro(response)["code"] == "not_found"


# Sessão


async def test_sem_cookie_as_rotas_protegidas_respondem_401(api):
    for caminho in ("/api/users/me", "/api/dashboard", "/api/documents"):
        response = await api.get(caminho)

        assert response.status_code == 401, caminho
        assert erro(response) == {
            "code": "unauthenticated",
            "message": "Faça login para continuar.",
        }


async def test_login_devolve_o_cookie_tca_session(api):
    response = await api.post(
        "/api/auth/login", json={"login": DEMO_USERNAME, "password": DEMO_PASSWORD}
    )

    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("tca_session=")
    assert "HttpOnly" in cookie and "Path=/api" in cookie and "SameSite=lax" in cookie
    assert response.json()["user"]["username"] == DEMO_USERNAME


async def test_login_aceita_email_no_lugar_do_username(api):
    response = await api.post(
        "/api/auth/login", json={"login": "demo@tca.local", "password": DEMO_PASSWORD}
    )

    assert response.status_code == 200


async def test_login_errado_responde_401_invalid_credentials(api):
    response = await api.post(
        "/api/auth/login", json={"login": DEMO_USERNAME, "password": "errada12345"}
    )

    assert response.status_code == 401
    assert erro(response)["code"] == "invalid_credentials"


async def test_login_sem_campos_responde_422_com_fields(api):
    response = await api.post("/api/auth/login", json={"login": "", "password": ""})

    assert response.status_code == 422
    assert erro(response)["fields"] == {
        "login": "Campo obrigatório.",
        "password": "Campo obrigatório.",
    }


async def test_sexta_tentativa_de_login_responde_429_com_retry_after(api):
    for _ in range(5):
        await api.post(
            "/api/auth/login", json={"login": DEMO_USERNAME, "password": "errada12345"}
        )

    response = await api.post(
        "/api/auth/login", json={"login": DEMO_USERNAME, "password": DEMO_PASSWORD}
    )

    assert response.status_code == 429
    assert erro(response)["code"] == "too_many_attempts"
    assert int(response.headers["retry-after"]) > 0


async def test_logout_apaga_o_cookie_e_a_sessao(logado):
    response = await logado.post("/api/auth/logout")

    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert (await logado.get("/api/users/me")).status_code == 401


async def test_logout_sem_sessao_tambem_responde_204(api):
    assert (await api.post("/api/auth/logout")).status_code == 204


async def test_metodo_que_muda_dados_sem_origin_responde_403(api):
    response = await api.post(
        "/api/auth/login",
        json={"login": DEMO_USERNAME, "password": DEMO_PASSWORD},
        headers={"Origin": "http://invasor.example"},
    )

    assert response.status_code == 403
    assert erro(response)["code"] == "forbidden_origin"


# Cadastro


async def test_cadastro_cria_o_usuario_e_ja_entra(api):
    response = await api.post(
        "/api/auth/register",
        data={
            "full_name": "Maria Eduarda",
            "username": "MariaEduarda",
            "email": "Maria@Example.com",
            "password": "senha-forte-123",
        },
    )

    assert response.status_code == 201
    user = response.json()["user"]
    # username e email são normalizados para minúsculas.
    assert user["username"] == "mariaeduarda"
    assert user["email"] == "maria@example.com"
    assert user["bio"] is None and user["avatar_url"] is None
    assert (await api.get("/api/users/me")).json()["user"]["id"] == user["id"]


async def test_cadastro_invalido_responde_422_com_um_campo_por_erro(api):
    response = await api.post(
        "/api/auth/register",
        data={"full_name": "Ma", "username": "A B", "email": "nao-email", "password": "123"},
    )

    assert response.status_code == 422
    assert set(erro(response)["fields"]) == {
        "full_name",
        "username",
        "email",
        "password",
    }


async def test_cadastro_recusa_senha_igual_ao_username(api):
    response = await api.post(
        "/api/auth/register",
        data={
            "full_name": "Pedro Henrique",
            "username": "pedrohenrique",
            "email": "pedro@example.com",
            "password": "pedrohenrique",
        },
    )

    assert response.status_code == 422
    assert "igual ao nome de usuário" in erro(response)["fields"]["password"]


@pytest.mark.parametrize(
    ("username", "email", "code"),
    [
        (DEMO_USERNAME, "outro@example.com", "username_taken"),
        ("outro.nome", "demo@tca.local", "email_taken"),
    ],
)
async def test_cadastro_repetido_responde_409(api, username, email, code):
    response = await api.post(
        "/api/auth/register",
        data={
            "full_name": "Pessoa Repetida",
            "username": username,
            "email": email,
            "password": "senha-forte-123",
        },
    )

    assert response.status_code == 409
    assert erro(response)["code"] == code


async def test_cadastro_com_foto_invalida_nao_grava_o_usuario(api):
    response = await api.post(
        "/api/auth/register",
        data={
            "full_name": "Izaías Silva",
            "username": "izaias",
            "email": "izaias@example.com",
            "password": "senha-forte-123",
        },
        files={"avatar": ("foto.png", b"isto nao e uma imagem", "image/png")},
    )

    assert response.status_code == 415
    assert erro(response)["code"] == "unsupported_image"
    entrada = await api.post(
        "/api/auth/login",
        json={"login": "izaias", "password": "senha-forte-123"},
    )
    assert entrada.status_code == 401


# Perfil, senha e foto


async def test_patch_altera_so_os_campos_enviados(logado):
    response = await logado.patch("/api/users/me", json={"bio": "Nova descrição."})

    assert response.status_code == 200
    user = response.json()["user"]
    assert user["bio"] == "Nova descrição."
    assert user["full_name"] == "Usuária de Demonstração"


async def test_trocar_o_email_exige_a_senha_atual(logado):
    sem_senha = await logado.patch("/api/users/me", json={"email": "novo@example.com"})

    assert sem_senha.status_code == 422
    assert erro(sem_senha)["code"] == "wrong_password"

    com_senha = await logado.patch(
        "/api/users/me",
        json={"email": "novo@example.com", "current_password": DEMO_PASSWORD},
    )

    assert com_senha.status_code == 200
    assert com_senha.json()["user"]["email"] == "novo@example.com"


async def test_senha_nova_invalida_responde_422_com_fields(logado):
    response = await logado.put(
        "/api/users/me/password",
        json={"current_password": DEMO_PASSWORD, "new_password": "curta"},
    )

    assert response.status_code == 422
    assert "new_password" in erro(response)["fields"]


async def test_trocar_a_senha_encerra_as_outras_sessoes(api):
    primeira = await api.post(
        "/api/auth/login", json={"login": DEMO_USERNAME, "password": DEMO_PASSWORD}
    )
    cookie_antigo = primeira.cookies["tca_session"]
    # Segunda sessão da mesma conta, como um login em outro navegador.
    await api.post(
        "/api/auth/login", json={"login": DEMO_USERNAME, "password": DEMO_PASSWORD}
    )

    response = await api.put(
        "/api/users/me/password",
        json={"current_password": DEMO_PASSWORD, "new_password": "outra-senha-123"},
    )

    assert response.status_code == 204
    # A sessão atual continua valendo; a antiga, não.
    assert (await api.get("/api/users/me")).status_code == 200
    antiga = await api.get(
        "/api/users/me", headers={"Cookie": f"tca_session={cookie_antigo}"}
    )
    assert antiga.status_code == 401


async def test_foto_de_perfil_sobe_aparece_e_e_removida(logado):
    envio = await logado.put(
        "/api/users/me/avatar", files={"avatar": ("foto.png", PNG, "image/png")}
    )

    assert envio.status_code == 200
    assert envio.json()["user"]["avatar_url"].startswith("/api/users/me/avatar?v=")

    imagem = await logado.get("/api/users/me/avatar")
    assert imagem.status_code == 200
    assert imagem.headers["content-type"] == "image/png"
    assert imagem.content == PNG

    assert (await logado.delete("/api/users/me/avatar")).status_code == 204
    assert (await logado.get("/api/users/me/avatar")).status_code == 404


async def test_foto_grande_demais_responde_413_file_too_large(logado):
    grande = PNG + b"\x00" * (2 * 1024 * 1024)

    response = await logado.put(
        "/api/users/me/avatar", files={"avatar": ("foto.png", grande, "image/png")}
    )

    assert response.status_code == 413
    assert erro(response)["code"] == "file_too_large"


# Dashboard


async def test_dashboard_traz_numeros_e_itens_recentes(logado):
    response = await logado.get("/api/dashboard")

    assert response.status_code == 200
    corpo = response.json()
    assert corpo["user"]["username"] == DEMO_USERNAME
    assert corpo["stats"]["documents"] == 4
    assert corpo["stats"]["summaries_done"] == 3
    assert corpo["stats"]["storage_quota_bytes"] == 500 * 1024 * 1024
    assert len(corpo["recent_documents"]) == 4
    assert len(corpo["recent_summaries"]) == 4


# Documentos


async def test_upload_devolve_201_com_o_documento(logado):
    document = await envia_pdf(logado, "relatorio.pdf")

    assert document["name"] == "relatorio.pdf"
    assert document["page_count"] == 2
    assert document["has_text"] is True
    assert document["size_bytes"] == len(PDF)
    assert document["summary_count"] == 0


async def test_upload_de_pdf_digitalizado_fica_sem_texto(logado):
    # "scan" no nome é a convenção do stub para um PDF só com imagem.
    document = await envia_pdf(logado, "oficio-scan.pdf")

    assert document["has_text"] is False
    pedido = await logado.post("/api/summaries", json={"document_ids": [document["id"]]})
    assert pedido.status_code == 422
    assert erro(pedido)["code"] == "document_without_text"


async def test_upload_guarda_so_o_nome_do_arquivo(logado):
    document = await envia_pdf(logado, "../../etc/passwd.pdf")

    assert document["name"] == "passwd.pdf"


@pytest.mark.parametrize(
    ("nome", "data", "status", "code"),
    [
        ("foto.png", PNG, 415, "unsupported_file"),
        ("renomeado.pdf", PNG, 415, "unsupported_file"),
        ("protegido.pdf", PDF + b"\n/Encrypt 9 0 R\n", 422, "pdf_encrypted"),
    ],
)
async def test_upload_recusa_arquivo_fora_do_contrato(
    logado, nome, data, status, code
):
    response = await logado.post(
        "/api/documents", files={"file": (nome, data, "application/pdf")}
    )

    assert response.status_code == status
    assert erro(response)["code"] == code


async def test_listagem_filtra_por_nome_e_pagina(logado):
    todos = await logado.get("/api/documents")
    assert todos.json()["total"] == 4

    filtrado = await logado.get("/api/documents", params={"q": "contrato"})
    assert filtrado.json()["total"] == 1
    assert filtrado.json()["items"][0]["name"] == "contrato-de-servicos.pdf"

    pagina = await logado.get("/api/documents", params={"limit": 2, "offset": 2})
    assert len(pagina.json()["items"]) == 2
    assert pagina.json()["total"] == 4


async def test_limit_fora_da_faixa_responde_422(logado):
    response = await logado.get("/api/documents", params={"limit": 0})

    assert response.status_code == 422
    assert erro(response)["code"] == "invalid_request"


async def test_documento_de_outro_usuario_responde_404(logado, api):
    alheio = (await logado.get("/api/documents")).json()["items"][0]["id"]
    await api.post("/api/auth/logout")
    await api.post(
        "/api/auth/register",
        data={
            "full_name": "Outra Pessoa",
            "username": "outra.pessoa",
            "email": "outra@example.com",
            "password": "senha-forte-123",
        },
    )

    response = await api.get(f"/api/documents/{alheio}")

    assert response.status_code == 404
    assert erro(response)["code"] == "document_not_found"


async def test_id_malformado_responde_404_e_nao_422(logado):
    response = await logado.get("/api/documents/nao-e-um-uuid")

    assert response.status_code == 404


async def test_arquivo_vem_como_pdf_inline_ou_anexo(logado):
    document = await envia_pdf(logado, "relatório anual.pdf")

    inline = await logado.get(f"/api/documents/{document['id']}/file")
    assert inline.status_code == 200
    assert inline.headers["content-type"] == "application/pdf"
    assert inline.headers["content-disposition"].startswith("inline; filename*=UTF-8''")
    assert inline.headers["x-content-type-options"] == "nosniff"
    assert inline.content.startswith(b"%PDF-")

    anexo = await logado.get(
        f"/api/documents/{document['id']}/file", params={"download": "1"}
    )
    assert anexo.headers["content-disposition"].startswith("attachment;")


async def test_exclusao_remove_o_documento_e_desliga_os_resumos(logado):
    detalhe = (await logado.get("/api/documents")).json()["items"]
    relatorio = next(d for d in detalhe if d["name"] == "relatorio-anual-2025.pdf")
    assert relatorio["summary_count"] == 2

    assert (await logado.delete(f"/api/documents/{relatorio['id']}")).status_code == 204

    assert (await logado.get(f"/api/documents/{relatorio['id']}")).status_code == 404
    resumos = (await logado.get("/api/summaries")).json()["items"]
    fontes = [fonte for resumo in resumos for fonte in resumo["documents"]]
    assert any(
        fonte["id"] is None and fonte["name"] == relatorio["name"] for fonte in fontes
    )


async def test_documento_em_uso_nao_pode_ser_excluido(logado):
    document = await envia_pdf(logado, "em-uso.pdf")
    pedido = await logado.post("/api/summaries", json={"document_ids": [document["id"]]})
    assert pedido.status_code == 202

    response = await logado.delete(f"/api/documents/{document['id']}")

    assert response.status_code == 409
    assert erro(response)["code"] == "document_in_use"


# Resumos


async def test_resumo_nasce_pending_e_fica_done_sozinho(logado):
    document = await envia_pdf(logado, "para-resumir.pdf")

    pedido = await logado.post("/api/summaries", json={"document_ids": [document["id"]]})

    assert pedido.status_code == 202
    summary = pedido.json()["summary"]
    assert summary["status"] == "pending"
    assert summary["kind"] == "single"
    assert summary["content"] is None
    assert summary["finished_at"] is None
    assert summary["documents"] == [{"id": document["id"], "name": document["name"]}]

    pronto = await espera_status(logado, summary["id"], "done")

    assert pronto["strategy"] == "direct"
    assert pronto["model"] == MODEL
    assert pronto["llm_calls"] == 1
    assert pronto["duration_ms"] is not None
    assert pronto["content"].startswith("## Visão geral")


def pdf_de(paginas: int) -> bytes:
    """PDF com N páginas. No stub, cada página enviada conta 1.800 caracteres,
    ou seja, 600 tokens estimados."""
    return build_pdf("Paginas", [["Texto."]] * paginas)


@pytest.mark.parametrize(
    ("paginas", "strategy", "chamadas"),
    [
        # 52 páginas = 31.200 tokens: direto, mesmo com mais de 40 páginas.
        (52, "direct", 1),
        # 100 páginas = 60.000 tokens, exatamente o limite do direto.
        (100, "direct", 1),
        # 101 páginas = 60.600 tokens: 3 trechos de até 30.000 e o reduce.
        (101, "map_reduce", 4),
        # 400 páginas = 240.000 tokens, o maior aceito: 8 trechos e o reduce.
        (400, "map_reduce", 9),
    ],
)
async def test_strategy_vem_dos_tokens_estimados_e_nao_das_paginas(
    logado, paginas, strategy, chamadas
):
    document = await envia_pdf(logado, f"doc-{paginas}.pdf", pdf_de(paginas))
    pedido = await logado.post("/api/summaries", json={"document_ids": [document["id"]]})
    assert pedido.status_code == 202

    pronto = await espera_status(logado, pedido.json()["summary"]["id"], "done")

    assert pronto["strategy"] == strategy
    assert pronto["llm_calls"] == chamadas
    assert pronto["prompt_tokens"] == paginas * 600


async def test_documento_acima_do_teto_de_tokens_nao_pode_ser_resumido(logado):
    # 401 páginas = 240.600 tokens estimados, acima dos 240.000.
    document = await envia_pdf(logado, "enorme.pdf", pdf_de(401))

    response = await logado.post("/api/summaries", json={"document_ids": [document["id"]]})

    assert response.status_code == 422
    assert erro(response) == {
        "code": "document_too_large_for_summary",
        "message": 'O documento "enorme.pdf" é grande demais para resumir.',
    }


async def test_resumo_de_varios_documentos_fica_consolidado(logado):
    primeiro = await envia_pdf(logado, "um.pdf")
    segundo = await envia_pdf(logado, "dois.pdf")

    pedido = await logado.post(
        "/api/summaries", json={"document_ids": [primeiro["id"], segundo["id"]]}
    )

    assert pedido.status_code == 202
    assert pedido.json()["summary"]["kind"] == "multi"

    pronto = await espera_status(logado, pedido.json()["summary"]["id"], "done")

    assert pronto["strategy"] == "consolidated"
    assert "um.pdf" in pronto["content"] and "dois.pdf" in pronto["content"]


async def test_documento_sem_texto_nao_pode_ser_resumido(logado):
    itens = (await logado.get("/api/documents", params={"q": "scan"})).json()["items"]

    response = await logado.post("/api/summaries", json={"document_ids": [itens[0]["id"]]})

    assert response.status_code == 422
    assert erro(response)["code"] == "document_without_text"


@pytest.mark.parametrize(
    "document_ids",
    [[], ["nao-e-uuid"], ["11111111-1111-4111-8111-111111111111"] * 2],
)
async def test_document_ids_invalidos_respondem_422(logado, document_ids):
    response = await logado.post("/api/summaries", json={"document_ids": document_ids})

    assert response.status_code == 422
    assert erro(response)["code"] == "invalid_request"


async def test_quarto_resumo_em_andamento_responde_429(logado):
    for indice in range(3):
        document = await envia_pdf(logado, f"fila-{indice}.pdf")
        pedido = await logado.post(
            "/api/summaries", json={"document_ids": [document["id"]]}
        )
        assert pedido.status_code == 202

    document = await envia_pdf(logado, "excedente.pdf")
    response = await logado.post("/api/summaries", json={"document_ids": [document["id"]]})

    assert response.status_code == 429
    assert erro(response)["code"] == "too_many_jobs"


async def test_resumo_em_andamento_nao_pode_ser_excluido(logado):
    document = await envia_pdf(logado, "apagar.pdf")
    summary = (
        await logado.post("/api/summaries", json={"document_ids": [document["id"]]})
    ).json()["summary"]

    em_andamento = await logado.delete(f"/api/summaries/{summary['id']}")

    assert em_andamento.status_code == 409
    assert erro(em_andamento)["code"] == "summary_in_progress"

    await espera_status(logado, summary["id"], "done")
    assert (await logado.delete(f"/api/summaries/{summary['id']}")).status_code == 204
    assert (await logado.get(f"/api/summaries/{summary['id']}")).status_code == 404


async def test_listagem_de_resumos_filtra_por_documento(logado):
    contrato = next(
        d
        for d in (await logado.get("/api/documents")).json()["items"]
        if d["name"] == "contrato-de-servicos.pdf"
    )

    response = await logado.get("/api/summaries", params={"document_id": contrato["id"]})

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["status"] == "failed"
    assert response.json()["items"][0]["error"]["code"] == "llm_timeout"


async def test_resumo_de_documento_com_erro_no_nome_termina_em_failed(logado):
    document = await envia_pdf(logado, "documento-com-erro.pdf")

    summary = (
        await logado.post("/api/summaries", json={"document_ids": [document["id"]]})
    ).json()["summary"]

    falhou = await espera_status(logado, summary["id"], "failed")

    assert falhou["error"]["code"] == "llm_unavailable"
    assert falhou["content"] is None
