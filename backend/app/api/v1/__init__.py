from fastapi import APIRouter

from app.api.v1 import (
    admin_integration,
    auth,
    collaboration,
    companies,
    contacts,
    dashboard,
    documents,
    finance,
    invoices,
    milestones,
    payments,
    planning,
    pro_integration,
    projects,
    purchases,
    quotes,
    search,
    sso,
    sync,
)

api_router = APIRouter()
api_router.include_router(admin_integration.router)
api_router.include_router(auth.router)
api_router.include_router(companies.router)
api_router.include_router(dashboard.router)
api_router.include_router(search.router)
api_router.include_router(contacts.router)
api_router.include_router(projects.router)
api_router.include_router(quotes.router)
api_router.include_router(invoices.router)
api_router.include_router(payments.router)
api_router.include_router(milestones.router)
api_router.include_router(finance.router)
api_router.include_router(purchases.router)
api_router.include_router(planning.router)
api_router.include_router(documents.router)
api_router.include_router(collaboration.router)
api_router.include_router(sync.router)
api_router.include_router(pro_integration.router)
api_router.include_router(sso.router)
