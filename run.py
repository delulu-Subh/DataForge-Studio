try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # Environment variables can still be configured directly in the shell.
    pass

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host=app.config.get("HOST", "127.0.0.1"),
            port=app.config.get("PORT", 5000),
            debug=app.config.get("DEBUG", False), threaded=True)
