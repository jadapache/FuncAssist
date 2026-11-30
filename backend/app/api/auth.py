from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from app.api.deps import (
    get_current_admin_user,
    get_current_user,
    get_user_repository,
)
from app.core.security import (
    clear_session_cookie,
    create_access_token,
    hash_password,
    set_session_cookie,
    verify_password,
)
from app.db.interfaces import IUserRepository

router = APIRouter(prefix="/auth", tags=["auth"])

_SENSITIVE_FIELDS = frozenset({"password_hash", "password_salt"})


def _sanitize_user(user: dict[str, Any]) -> dict[str, Any]:
    """Retorna el diccionario del usuario sin campos sensibles de contraseña."""
    return {k: v for k, v in user.items() if k not in _SENSITIVE_FIELDS}


import re

USERNAME_REGEX = re.compile(r"^[a-zA-Z0-9]+$")
PASSWORD_REGEX = re.compile(r"^(?=.*[A-Z])(?=.*\d)(?=.*[^A-Za-z0-9]).{10,}$")
EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=20)
    password: str = Field(min_length=10)
    email: str = Field(min_length=3, max_length=120)
    full_name: str = Field(min_length=1, max_length=80)
    role: str = "user"

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        v_stripped = v.strip()
        if not USERNAME_REGEX.match(v_stripped):
            raise ValueError("El nombre de usuario admite solo letras y números")
        return v_stripped


class LoginRequest(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class AuthResponse(BaseModel):
    status: str = "approved"
    message: str = ""
    user: dict[str, Any]


_PASSWORD_RULE = "La contraseña debe tener al menos 10 caracteres, una letra mayúscula, un número y un carácter especial."


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _require_valid_email(email: str) -> None:
    if not EMAIL_REGEX.match(email):
        raise _bad_request("El correo electrónico ingresado no es válido.")


def _require_valid_password(password: str) -> None:
    if not PASSWORD_REGEX.match(password):
        raise _bad_request(_PASSWORD_RULE)


def _start_session(response: Response, user: dict[str, Any], default_role: str) -> None:
    """Sign the user in: issue the access token and set it as the session cookie."""
    token = create_access_token({
        "sub": str(user["id"]),
        "username": str(user["username"]),
        "role": str(user.get("role", default_role)),
    })
    set_session_cookie(response, token)


@router.post("/register", response_model=AuthResponse)
async def register(
    body: RegisterRequest,
    response: Response,
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    username = body.username  # already trimmed and checked by the request model
    full_name = body.full_name.strip()
    email = body.email.strip()

    if len(username) < 3:
        raise _bad_request("El nombre de usuario debe tener entre 3 y 20 caracteres.")
    if not full_name:
        raise _bad_request("El nombre completo es requerido.")
    _require_valid_email(email)
    _require_valid_password(body.password)
    if await user_repo.get_by_username(username):
        raise _bad_request(f"El usuario '{username}' ya está registrado.")

    pwd_hash, pwd_salt = hash_password(body.password)
    user = await user_repo.create_user_with_password(
        username=username,
        password_hash=pwd_hash,
        password_salt=pwd_salt,
        email=email,
        full_name=full_name,
        role=body.role,
        status="pending",
    )

    clean_user = _sanitize_user(user)
    if clean_user.get("status", "pending") == "approved":
        _start_session(response, clean_user, default_role="admin")
        return {
            "status": "approved",
            "message": "Cuenta creada y aprobada automáticamente como Administrador.",
            "user": clean_user,
        }

    return {
        "status": "pending",
        "message": "Solicitud de acceso enviada correctamente. Un administrador debe aprobar tu cuenta antes de que puedas ingresar.",
        "user": clean_user,
    }


@router.post("/login", response_model=AuthResponse)
async def login(
    body: LoginRequest,
    response: Response,
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    user = await user_repo.get_by_username(body.username)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nombre de usuario o contraseña incorrectos.",
        )

    pwd_hash = user.get("password_hash")
    pwd_salt = user.get("password_salt")

    if not pwd_hash or not pwd_salt:
        new_hash, new_salt = hash_password(body.password)
        await user_repo.update(user["id"], {"password_hash": new_hash, "password_salt": new_salt})
        pwd_hash, pwd_salt = new_hash, new_salt

    if not verify_password(body.password, pwd_hash, pwd_salt):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nombre de usuario o contraseña incorrectos.",
        )

    user_status = user.get("status", "approved")
    if user_status == "pending":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu solicitud de acceso está pendiente de aprobación por el administrador.",
        )
    elif user_status == "rejected":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu solicitud de acceso ha sido rechazada por el administrador.",
        )

    clean_user = _sanitize_user(user)
    _start_session(response, clean_user, default_role="user")

    return {
        "status": user_status,
        "message": "Inicio de sesión exitoso.",
        "user": clean_user,
    }


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> Response:
    """Cierra la sesion del navegador eliminando la cookie HttpOnly (SEC-02)."""
    clear_session_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me")
async def get_me(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return {"user": current_user}


class UpdateProfileRequest(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None


def _profile_updates(body: UpdateProfileRequest) -> dict[str, Any]:
    """Fields to change from a profile request: only the non-empty ones, validated."""
    updates: dict[str, Any] = {}
    full_name = (body.full_name or "").strip()
    if len(full_name) > 80:
        raise _bad_request("El nombre completo no puede superar los 80 caracteres.")
    if full_name:
        updates["full_name"] = full_name

    email = (body.email or "").strip()
    if email:
        _require_valid_email(email)
        updates["email"] = email

    password = (body.password or "").strip()
    if password:
        _require_valid_password(password)
        updates["password_hash"], updates["password_salt"] = hash_password(password)
    return updates


@router.put("/me")
async def update_me(
    body: UpdateProfileRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    updates = _profile_updates(body)
    if updates:
        updated = await user_repo.update(current_user["id"], updates)
        if updated:
            current_user = _sanitize_user(updated)

    return {"message": "Perfil actualizado exitosamente.", "user": current_user}


@router.get("/access-requests")
async def get_access_requests(
    _admin: dict[str, Any] = Depends(get_current_admin_user),
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    pending = await user_repo.get_pending_users()
    clean_pending = [_sanitize_user(u) for u in pending]
    return {"requests": clean_pending}


async def _review_access_request(user_repo: IUserRepository, user_id: str, new_status: str) -> dict[str, Any]:
    if not await user_repo.get_by_id(user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solicitud no encontrada.")
    updated = await user_repo.update_user_status(user_id, new_status)
    return {"status": new_status, "user": _sanitize_user(updated or {})}


@router.post("/access-requests/{user_id}/approve")
async def approve_access_request(
    user_id: str,
    _admin: dict[str, Any] = Depends(get_current_admin_user),
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    return await _review_access_request(user_repo, user_id, "approved")


@router.post("/access-requests/{user_id}/reject")
async def reject_access_request(
    user_id: str,
    _admin: dict[str, Any] = Depends(get_current_admin_user),
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    return await _review_access_request(user_repo, user_id, "rejected")
