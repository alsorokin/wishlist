"""Export the API contract without starting a server or opening a database."""

import json

from fastapi import FastAPI

from . import api, auth

if __name__ == "__main__":
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(api.router)
    print(json.dumps(app.openapi()))
