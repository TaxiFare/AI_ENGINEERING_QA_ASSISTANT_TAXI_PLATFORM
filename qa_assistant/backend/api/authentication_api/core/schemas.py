from pydantic import BaseModel, Field, SecretStr, model_validator
from typing_extensions import Self


class UserCredentials(BaseModel):
    username: str = Field(..., min_length=3, max_length=20)
    password: SecretStr = Field(..., min_length=8)


class RegisterUser(UserCredentials):
    password_confirm: SecretStr

    @model_validator(mode="after")
    def passwords_match(self) -> Self:
        if self.password.get_secret_value() != self.password_confirm.get_secret_value():
            raise ValueError("Passwords do not match")
        return self
