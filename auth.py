"""
JWT authentication for the Daycoval Leads API.

Credentials are hardcoded for the PoC.
Replace with a proper user database / Azure AD in production.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from pydantic import BaseModel

# config.py está em agent/; o path é adicionado por main.py antes desta import
from config import settings  # noqa: E402


# # Config

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 480  # 8 hours

# Hardcoded users: username → plaintext password (PoC only)
_USERS: dict[str, str] = {
    "daycoval": "daycoval123",
    "daycoval1": "daycoval123",
    "daycoval2": "daycoval123",
    "daycoval3": "daycoval123",
    "daycoval4": "daycoval123",
    "daycoval5": "daycoval123",
    "admin": "admin123",
}

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")
router = APIRouter()



# # Schemas

class Token(BaseModel):
    access_token: str
    token_type: str


class UserInfo(BaseModel):
    username: str



# # Helpers

def _authenticate(username: str, password: str) -> str | None:
    """Return username if credentials are valid, else None."""
    stored = _USERS.get(username)
    if stored is None or stored != password:
        return None
    return username


def _create_token(username: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode({"sub": username, "exp": expire}, settings.JWT_SECRET_KEY, algorithm=ALGORITHM)



# # Dependency

def get_current_user(token: Annotated[str, Depends(oauth2_scheme)]) -> str:
    """FastAPI dependency — validates JWT and returns username."""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[ALGORITHM])
        username: str | None = payload.get("sub")
        if username is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return username
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")



# # Endpoints

@router.post("/login", response_model=Token)
async def login(form_data: OAuth2PasswordRequestForm = Depends()):
    user = _authenticate(form_data.username, form_data.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    return Token(access_token=_create_token(user), token_type="bearer")


@router.get("/me", response_model=UserInfo)
async def me(username: str = Depends(get_current_user)):
    return UserInfo(username=username)
