# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Input contracts for API-key administration of login accounts."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, StringConstraints

from contracts.access.identity import ManagedUserSelection

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
GroupId = Annotated[int, Field(gt=0, le=2147483647)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=1024)]


class AccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[Identifier] = Field(min_length=1, max_length=100)
    group_ids: list[GroupId] | None = Field(default=None, max_length=500)


class ResetPassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admin_password: Password
    password: Password | None = None


class DeleteSelection(ManagedUserSelection):
    model_config = ConfigDict(extra="forbid")


class InitialAdmin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    username: Identifier
    password: Password


class TenantName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_name: Identifier


class NewTenant(TenantName):
    initial_admin: InitialAdmin | None = None
    skill_names: list[Identifier] = Field(default_factory=list, max_length=500)
    locale: Literal["zh", "en"] | None = None
