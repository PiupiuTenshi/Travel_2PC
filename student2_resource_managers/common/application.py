"""Build either RM with an explicit database, including in isolated tests."""
from pathlib import Path

from fastapi import FastAPI

from common.api_router import create_transaction_router
from common.coordinator_api import coordinator_router
from common.transaction_manager import TransactionManager


def create_app(service: str, db_path: Path) -> FastAPI:
    tm = TransactionManager(db_path)
    name = service.capitalize()
    title = f"{name} Resource Manager"
    app = FastAPI(
        title=title,
        description=f"{name} Database Server for Distributed 2PC",
        version="1.0.0",
    )
    app.include_router(create_transaction_router(tm, service))
    app.include_router(coordinator_router(tm))

    @app.get("/")
    def root():
        return {"service": title, "message": f"{name} Server is running"}

    @app.get("/health")
    def health_check():
        return {"service": service, "status": "healthy"}

    @app.get("/resources")
    def get_resources():
        if not tm.db_path.is_file():
            return {"service": service, "error": "Database not found"}
        resources = tm.list_resources_with_availability()
        return {"service": service, "resources": resources, "count": len(resources)}

    return app
