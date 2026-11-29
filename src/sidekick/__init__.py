import os


def main() -> None:
    import uvicorn  # ここで取り込む(Workers では uvicorn を使わず、このパッケージを取り込むだけなので)

    uvicorn.run(
        "sidekick.app:app",
        host=os.environ.get("SIDEKICK_HOST", "127.0.0.1"),
        port=int(os.environ.get("SIDEKICK_PORT", "8000")),
        env_file=".env" if os.path.exists(".env") else None,
    )
