from __future__ import annotations

from enum import Enum


class RoleName(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    MANAGER = "manager"
    MEMBER = "member"


PERMISSION_MODULES = (
    "dashboard",
    "contacts",
    "quotes",
    "invoices",
    "payments",
    "projects",
    "profitability",
    "finance",
    "purchases",
    "planning",
    "documents",
    "collaboration",
    "settings",
)

ACTIONS = ("view", "create", "edit", "delete", "admin")

DEFAULT_ROLE_PERMISSIONS: dict[str, dict[str, set[str]]] = {
    RoleName.OWNER.value: {m: set(ACTIONS) for m in PERMISSION_MODULES},
    RoleName.ADMIN.value: {
        m: {"view", "create", "edit", "delete", "admin" if m == "settings" else "edit"}
        for m in PERMISSION_MODULES
    },
    RoleName.MANAGER.value: {
        "dashboard": {"view"},
        "contacts": {"view", "create", "edit"},
        "quotes": {"view", "create", "edit"},
        "invoices": {"view"},
        "payments": {"view"},
        "projects": {"view", "create", "edit"},
        "profitability": {"view"},
        "finance": {"view", "create"},
        "purchases": {"view", "create", "edit"},
        "planning": {"view", "create", "edit", "delete"},
        "documents": {"view", "create", "edit"},
        "collaboration": {"view", "create", "edit"},
        "settings": {"view"},
    },
    RoleName.MEMBER.value: {
        "dashboard": {"view"},
        "contacts": {"view"},
        "quotes": set(),
        "invoices": set(),
        "payments": set(),
        "projects": {"view"},
        "profitability": set(),
        "finance": set(),
        "purchases": {"view", "create"},
        "planning": {"view", "create", "edit"},
        "documents": {"view", "create"},
        "collaboration": {"view", "create"},
        "settings": set(),
    },
}


def has_permission(
    role: str,
    module: str,
    action: str,
    custom_matrix: dict[str, list[str]] | None = None,
) -> bool:
    if role == RoleName.OWNER.value:
        return True
    if custom_matrix and module in custom_matrix:
        allowed = set(custom_matrix[module])
    else:
        allowed = DEFAULT_ROLE_PERMISSIONS.get(role, {}).get(module, set())
    return action in allowed or "admin" in allowed
