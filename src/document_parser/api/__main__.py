"""Entry point: `python -m document_parser.api`."""

import uvicorn

from ..infrastructure.runtime import int_env
from .bootstrap import api_from_env
from .http.app import create_app


def main() -> None:
    uvicorn.run(create_app(api_from_env()), host="0.0.0.0", port=int_env("PORT", 3000), access_log=False)


if __name__ == "__main__":
    main()
