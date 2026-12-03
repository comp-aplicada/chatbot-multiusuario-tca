"""Regras dos campos do usuário (spec, seções 6.3 e 7.2).

As mensagens são as mesmas do front (`frontend/src/lib/validation.ts`), porque
ele mostra `error.fields` embaixo de cada campo. O cadastro usa todas; a edição
de perfil (#60) usa nome, email e descrição.

Cada função devolve o valor normalizado ou levanta `FieldError` com a
mensagem; quem chama junta os erros num `validation_error(fields)`.
"""

import re

from email_validator import EmailNotValidError, validate_email

MESSAGES = {
    "full_name": "Informe o nome completo, com 3 a 120 caracteres.",
    "username": (
        "Use de 3 a 30 caracteres: letras minúsculas, números, ponto e sublinhado."
    ),
    "email": "Informe um email válido.",
    "password": "A senha precisa ter de 8 a 128 caracteres.",
    "password_identity": "A senha não pode ser igual ao nome de usuário nem ao email.",
    "bio": "A descrição pode ter até 500 caracteres.",
    "required": "Campo obrigatório.",
}

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.]+$")


class FieldError(ValueError):
    """Valor inválido num campo; a mensagem vai para `error.fields`."""


def full_name(value: str | None) -> str:
    if value is None:
        raise FieldError(MESSAGES["required"])
    value = value.strip()
    if not 3 <= len(value) <= 120:
        raise FieldError(MESSAGES["full_name"])
    return value


def username(value: str | None) -> str:
    """Minúsculas: a unicidade não diferencia maiúsculas (6.3)."""
    if value is None:
        raise FieldError(MESSAGES["required"])
    value = value.strip().lower()
    if not 3 <= len(value) <= 30 or not USERNAME_PATTERN.match(value):
        raise FieldError(MESSAGES["username"])
    return value


def email(value: str | None) -> str:
    """Email válido pelo `email-validator`, até 254 caracteres, em minúsculas.

    Sem checagem de DNS (`check_deliverability=False`): a API não depende de
    rede para validar um cadastro.
    """
    if value is None:
        raise FieldError(MESSAGES["required"])
    value = value.strip()
    if len(value) > 254:
        raise FieldError(MESSAGES["email"])
    try:
        normalized = validate_email(value, check_deliverability=False).normalized
    except EmailNotValidError:
        raise FieldError(MESSAGES["email"]) from None
    return normalized.lower()


def password(value: str | None, *, username: str, email: str) -> str:
    """8 a 128 caracteres, sem exigência de composição (NIST SP 800-63B),
    diferente do username e do email. A senha não passa por strip()."""
    if value is None or value == "":
        raise FieldError(MESSAGES["required"])
    if not 8 <= len(value) <= 128:
        raise FieldError(MESSAGES["password"])
    if value.lower() in {username.lower(), email.lower()}:
        raise FieldError(MESSAGES["password_identity"])
    return value


def bio(value: str | None) -> str | None:
    """Até 500 caracteres; vazia ou só espaços vira None (grava NULL)."""
    if value is None:
        return None
    value = value.strip()
    if len(value) > 500:
        raise FieldError(MESSAGES["bio"])
    return value or None
