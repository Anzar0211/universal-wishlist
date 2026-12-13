from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class EmailInput(Input):
    email: EmailStr = Field(max_length=254)

    @field_validator("email", mode="before")
    @classmethod
    def trim_email(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        return value.lower()


class Register(EmailInput):
    password: SecretStr = Field(min_length=12, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)
    organization_name: str | None = Field(default=None, min_length=1, max_length=150)
    invitation_token: SecretStr | None = Field(
        default=None, min_length=40, max_length=256
    )

    @field_validator("display_name", "organization_name", mode="before")
    @classmethod
    def strip_names(cls, value):
        return value.strip() if isinstance(value, str) else value


class Login(EmailInput):
    password: SecretStr = Field(min_length=1, max_length=128)
    client_type: Literal["web", "mobile"] = "web"


class ProfileUpdate(Input):
    display_name: str = Field(default=None, min_length=1, max_length=100)
    organization_name: str | None = Field(default=None, min_length=1, max_length=150)

    @field_validator("display_name", "organization_name", mode="before")
    @classmethod
    def strip_names(cls, value):
        return value.strip() if isinstance(value, str) else value


class RefreshInput(Input):
    refresh_token: str | None = Field(default=None, min_length=40, max_length=256)


class ChangePassword(Input):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    email_verified_at: datetime | None
    display_name: str
    organization_name: str | None
    platform_role: Literal["user", "admin"]
    created_at: datetime
    updated_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserResponse


class MobileTokenResponse(TokenResponse):
    refresh_token: str


class VerificationConfirm(Input):
    token: SecretStr = Field(min_length=40, max_length=256)


class EnrollmentResponse(BaseModel):
    status: Literal["accepted"] = "accepted"
    message: str = "If applicable, check your email or sign in to continue."
