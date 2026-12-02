def main() -> None:
    import uvicorn

    uvicorn.run(
        "webapp.server:create_app",
        factory=True,
        host="127.0.0.1",
        port=8765,
        access_log=False,
    )


if __name__ == "__main__":
    main()