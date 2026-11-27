"""Start the FastAPI development server from this backend directory."""

from pathlib import Path
import os

import uvicorn


def main() -> None:
    os.chdir(Path(__file__).resolve().parent)
    uvicorn.run("app.api:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    main()
