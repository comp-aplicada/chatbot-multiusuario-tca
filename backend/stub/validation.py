"""Normalização e validação dos campos do contrato (seções 7.2 e 7.3).

As regras são as mesmas do front (`frontend/src/lib/validation.ts`): o que o
formulário já barra, a API barra de novo.
"""

import re

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.]+$")
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)

FIELD_MESSAGES = {
    "full_name": "Informe o nome completo, com 3 a 120 caracteres.",
    "username": (
        "Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado."
    ),
    "email": "Informe um email válido.",
    "password": "A senha precisa ter de 8 a 128 caracteres.",
    "password_equals_identity": (
        "A senha não pode ser igual ao nome de usuário nem ao email."
    ),
    "bio": "A descrição pode ter até 500 caracteres.",
    "required": "Campo obrigatório.",
}

# Marcador de "campo não enviado", para distinguir de None (bio apagada).
AUSENTE = object()


def is_uuid(value: str) -> bool:
    return bool(UUID_PATTERN.match(value))


def normalize_full_name(value: str) -> str | None:
    trimmed = value.strip()
    return trimmed if 3 <= len(trimmed) <= 120 else None


def normalize_username(value: str) -> str | None:
    lowered = value.strip().lower()
    if 3 <= len(lowered) <= 30 and USERNAME_PATTERN.match(lowered):
        return lowered
    return None


def normalize_email(value: str) -> str | None:
    lowered = value.strip().lower()
    if len(lowered) <= 254 and EMAIL_PATTERN.match(lowered):
        return lowered
    return None


def password_problem(password: str, username: str, email: str) -> str | None:
    if not 8 <= len(password) <= 128:
        return FIELD_MESSAGES["password"]
    lowered = password.lower()
    if lowered in (username.lower(), email.lower()):
        return FIELD_MESSAGES["password_equals_identity"]
    return None


def normalize_bio(value: str | None) -> str | None | object:
    """Devolve o texto, None quando vazia, ou AUSENTE quando passa de 500."""
    if value is None:
        return None
    trimmed = value.strip()
    if len(trimmed) > 500:
        return AUSENTE
    return trimmed or None


def detect_image_type(data: bytes) -> str | None:
    """Tipo pela assinatura do arquivo, não pelo Content-Type enviado."""
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def sanitize_file_name(name: str) -> str:
    """Só o nome do arquivo, sem caminho e sem caracteres de controle."""
    base = re.split(r"[\\/]", name)[-1]
    cleaned = "".join(c for c in base if ord(c) >= 32 and ord(c) != 127).strip()
    return (cleaned or "documento.pdf")[:255]
