from fastapi import APIRouter

from app.core.dependencies import DB, CurrentUser
from app.schemas.auth import ProfileUpdate, UserResponse
from app.services.auth import lock_user

router = APIRouter(prefix="/users", tags=["account"])


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser):
    return user


@router.patch("/me", response_model=UserResponse)
def update_me(data: ProfileUpdate, user: CurrentUser, db: DB):
    user = lock_user(db, user.id)
    for name, value in data.model_dump(exclude_unset=True).items():
        setattr(user, name, value)
    db.commit()
    return user
