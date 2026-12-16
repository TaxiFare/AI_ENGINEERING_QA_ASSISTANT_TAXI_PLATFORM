from fastapi import FastAPI

from backend.api.authentication_api.routes import login, signup, verify

app = FastAPI(title="Auth API")

app.include_router(signup.router, tags=["signup"])
app.include_router(login.router, tags=["login"])
app.include_router(verify.router, tags=["verify"])
