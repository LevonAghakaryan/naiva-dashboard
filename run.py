import uvicorn

from core.config import settings

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app", host=settings.host, port=settings.port, reload=settings.debug and not settings.is_production,
        # X-Forwarded-For / -Proto only from our own reverse proxy (cloudflared on this machine), so the login
        # limiter sees the real client IP and nobody can fake one.
        proxy_headers=True, forwarded_allow_ips=settings.forwarded_allow_ips,
        server_header=False,  # don't advertise the server software
        timeout_keep_alive=5, h11_max_incomplete_event_size=16 * 1024,
    )
