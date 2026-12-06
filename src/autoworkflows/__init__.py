"""AutoWorkflows package entry point."""


def main() -> None:
    """Run the HTTP server on 0.0.0.0 with the port from settings (PORT, default 8000)."""
    import uvicorn

    from autoworkflows.infra.settings import get_settings

    settings = get_settings()
    uvicorn.run("autoworkflows.main:app", host="0.0.0.0", port=settings.port)
