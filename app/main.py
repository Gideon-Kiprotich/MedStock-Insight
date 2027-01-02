from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import (
    alerts,
    audit,
    auth,
    batches,
    consumption,
    dashboard,
    decision_support,
    experiments,
    facilities,
    forecasts,
    inventory,
    medicines,
    models,
    purchase_orders,
    redistributions,
    refresh_jobs,
    risk,
    system_settings,
    transfers,
    users,
)
from app.core.config import get_settings

settings = get_settings()

app = FastAPI(title=settings.app_name, version="0.1.0", debug=settings.debug)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")
app.include_router(facilities.router, prefix="/api/v1")
app.include_router(medicines.router, prefix="/api/v1")
app.include_router(inventory.router, prefix="/api/v1")
app.include_router(batches.router, prefix="/api/v1")
app.include_router(models.router, prefix="/api/v1")
app.include_router(forecasts.router, prefix="/api/v1")
app.include_router(risk.router, prefix="/api/v1")
app.include_router(alerts.router, prefix="/api/v1")
app.include_router(redistributions.router, prefix="/api/v1")
app.include_router(transfers.router, prefix="/api/v1")
app.include_router(purchase_orders.router, prefix="/api/v1")
app.include_router(audit.router, prefix="/api/v1")
app.include_router(consumption.router, prefix="/api/v1")
app.include_router(system_settings.router, prefix="/api/v1")
app.include_router(dashboard.router, prefix="/api/v1")
app.include_router(decision_support.router, prefix="/api/v1")
app.include_router(experiments.router, prefix="/api/v1")
app.include_router(refresh_jobs.router, prefix="/api/v1")


@app.get("/health", tags=["System"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "medstock-insight-api"}
