import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "sidekick.app:app",
        host=os.environ.get("SIDEKICK_HOST", "127.0.0.1"),
        port=int(os.environ.get("SIDEKICK_PORT", "8000")),
        env_file=".env" if os.path.exists(".env") else None,
    )
