import os
import bcrypt
from fastapi.templating import Jinja2Templates
from itsdangerous import URLSafeTimedSerializer
from fastapi import Request, Depends
from sqlalchemy.orm import Session, joinedload
from .database import get_db, SessionLocal
from . import models
from .appwrite_helper import get_user_by_id

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

serializer = URLSafeTimedSerializer(os.getenv("SECRET_KEY", "a_very_secret_key_for_sessions"))

def verify_password(plain_password, hashed_password):
    if isinstance(hashed_password, str):
        hashed_password = hashed_password.encode('utf-8')
    return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password)

def get_password_hash(password):
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def get_current_user(request: Request, db: Session = Depends(get_db)):
    user_id = request.cookies.get("user_id")
    if not user_id: return None
    try:
        user = get_user_by_id(user_id)
        if user:
             return user
        
        uid = int(user_id)
        return db.query(models.User).options(joinedload(models.User.assessment)).filter(models.User.id == uid).first()
    except Exception: return None
