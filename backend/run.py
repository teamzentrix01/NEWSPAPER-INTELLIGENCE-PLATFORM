"""Start the FastAPI development server from this backend directory."""

from pathlib import Path
import os

import subprocess
import sys


def main() -> None:
    os.chdir(Path(__file__).resolve().parent)
    python = Path.cwd() / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if sys.prefix == sys.base_prefix and python.is_file():
        raise SystemExit(subprocess.call([str(python), "run.py"]))

    import uvicorn

    # Keep the server alive across source edits and avoid nested OCR thread pools.
    for name in ("OMP_THREAD_LIMIT", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(name, "1")
    uvicorn.run("app.api:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
