from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import AuthContext, get_auth_context

router = APIRouter(prefix="/integrations/pro", tags=["Passerelle future BâtiSwift Pro"])


@router.get("/capabilities")
def pro_capabilities(ctx: AuthContext = Depends(get_auth_context)) -> dict[str, object]:
    """Contrat en lecture seule préparé pour une future intégration optionnelle BâtiSwift Pro.
    BâtiSwift Laz reste 100 % autonome sans dépendance à l'IA."""
    return {
        "company_id": ctx.company.id,
        "autonomous_mode": True,
        "pro_connected": False,
        "available_read_scopes": [
            "projects:read",
            "quotes:read",
            "profitability:read",
            "tasks:read",
        ],
        "note": "Aucune donnée n'est transmise vers un service IA externe tant que l'entreprise n'active pas BâtiSwift Pro.",
    }
