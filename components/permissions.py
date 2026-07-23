from __future__ import annotations

from dataclasses import dataclass


ROLE_ACCESS = "acesso"
ROLE_EDIT = "edicao"


@dataclass(frozen=True)
class AuthProfile:
    name: str
    can_read: bool
    can_write: bool
    can_admin: bool


def _normalize_role(role: str) -> str:
    return str(role or "").strip().lower()


def has_client_role(roles: list[str], role: str) -> bool:
    wanted = _normalize_role(role)
    return wanted in {_normalize_role(r) for r in roles}


def profile_from_client_roles(roles: list[str]) -> AuthProfile:
    normalized = [_normalize_role(r) for r in roles]
    if has_client_role(normalized, ROLE_EDIT):
        return AuthProfile("edicao", True, True, True)
    if has_client_role(normalized, ROLE_ACCESS):
        return AuthProfile("acesso", True, False, False)
    return AuthProfile("denied", False, False, False)
