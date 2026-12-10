from fastapi import APIRouter, Response

from app.services import health as health_service

router = APIRouter(tags=["health"])


@router.get("/health/scanner")
async def scanner(response: Response) -> dict:
    """Upload scanning: built-in checks, and ClamAV's state. 503 if ClamAV is required but down."""
    from app.services import malware

    st = await malware.status()
    if st["required"] and st["clamav"] not in ("ok", "not configured"):
        response.status_code = 503
    return st


@router.get("/health")
async def health(response: Response) -> dict[str, str]:
    """Liveness check: returns 200 when the database and Redis are reachable, else 503."""
    db_ok = await health_service.check_database()
    redis_ok = await health_service.check_redis()
    ok = db_ok and redis_ok
    if not ok:
        response.status_code = 503
    return {
        "status": "ok" if ok else "degraded",
        "database": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
    }
