import os
import uuid
import datetime
from fastapi import APIRouter, Request, Depends, Form, HTTPException, status, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from .. import models
from ..database import get_db
from ..email_utils import send_email, get_reset_password_template
from ..appwrite_client import account, databases, DB_ID, COLLECTIONS
from ..appwrite_helper import get_user_by_email
from ..utils.cache_utils import user_cache
from ..dependencies import templates, serializer, get_password_hash, verify_password

router = APIRouter()

@router.get("/signup", response_class=HTMLResponse)
async def signup_page(request: Request):
    try:
        template = templates.get_template("signup.html")
        content = template.render({"request": request})
        return HTMLResponse(content=content)
    except Exception as e:
        import traceback
        return HTMLResponse(content=f"Template Error: {e}<br><pre>{traceback.format_exc()}</pre>", status_code=500)

@router.post("/signup")
async def signup(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    full_name: str = Form(...),
    contact_number: str = Form(...),
    role: str = Form("student"),
    db: Session = Depends(get_db)
):
    user = db.query(models.User).filter(models.User.email == email).first()
    if user:
        return templates.TemplateResponse(request=request, name="signup.html", context={"error": "Email already exists"})
    
    try:
        user_id = str(uuid.uuid4())[:20]
        try:
            appwrite_user = account.create(user_id=user_id, email=email, password=password, name=full_name)
        except Exception as ae:
            print(f"Appwrite Signup Error: {ae}")
            return templates.TemplateResponse(request=request, name="signup.html", context={"error": f"Appwrite error: {ae}"})

        hashed_pw = get_password_hash(password)
        new_user = models.User(id=None, email=email, hashed_password=hashed_pw, full_name=full_name, contact_number=contact_number, role=role)
        db.add(new_user)
        db.flush()
        
        try:
            databases.create_document(
                database_id=DB_ID,
                collection_id=COLLECTIONS["users"],
                document_id=user_id,
                data={
                    "email": email,
                    "full_name": full_name,
                    "contact_number": contact_number,
                    "role": role,
                    "local_id": new_user.id
                }
            )
        except Exception as de:
            print(f"Appwrite DB Error: {de}")

        if role == "counsellor":
            c_profile = models.CounsellorProfile(user_id=new_user.id)
            db.add(c_profile)
        
        db.commit()
    except Exception as e:
        print(f"Signup error: {e}")
        db.rollback()
        return templates.TemplateResponse(request=request, name="signup.html", context={"error": "An error occurred during signup. Please try again."})
    
    return RedirectResponse(url="/login?message=Account created with Appwrite! Please login.", status_code=status.HTTP_302_FOUND)

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    try:
        template = templates.get_template("login.html")
        content = template.render({"request": request})
        return HTMLResponse(content=content)
    except Exception as e:
        import traceback
        return HTMLResponse(content=f"Template Error: {e}<br><pre>{traceback.format_exc()}</pre>", status_code=500)

@router.post("/login")
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    appwrite_user = None
    try:
        session = account.create_email_password_session(email, password)
        appwrite_user = get_user_by_email(email)
    except Exception as ae:
        print(f"Appwrite Login Failed: {ae}")
    
    user = db.query(models.User).filter(models.User.email == email).first()
    
    if not appwrite_user and (not user or not verify_password(password, user.hashed_password)):
         return templates.TemplateResponse(request=request, name="login.html", context={"error": "Invalid credentials"})
    
    effective_user = appwrite_user if appwrite_user else user
    
    try:
        try:
            session = account.create_email_password_session(email, password)
        except Exception as ae:
            print(f"Appwrite Login Error: {ae}")
    except Exception as e:
        print(f"Login/Appwrite error: {e}")

    user_cache.set_user_status(effective_user.id, {"is_suspended": getattr(effective_user, 'is_suspended', False)})
    
    response = RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key="user_id", 
        value=str(effective_user.id), 
        max_age=30 * 24 * 60 * 60,
        httponly=True,
        samesite="lax"
    )
    return response

@router.get("/logout")
async def logout(response: Response):
    response = RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    response.delete_cookie("user_id")
    return response

@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(request: Request):
    try:
        template = templates.get_template("forgot_password.html")
        content = template.render({"request": request})
        return HTMLResponse(content=content)
    except Exception as e:
        import traceback
        return HTMLResponse(content=f"Template Error: {e}<br><pre>{traceback.format_exc()}</pre>", status_code=500)

@router.post("/forgot-password")
async def forgot_password(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    db: Session = Depends(get_db)
):
    user = db.query(models.User).filter(models.User.email == email).first()
    if user:
        token = serializer.dumps(email, salt="password-reset-salt")
        reset_link = f"{request.base_url}reset-password/{token}"
        
        background_tasks.add_task(
            send_email,
            email,
            "Reset Your CareStance Password 🔒",
            get_reset_password_template(user.full_name, reset_link)
        )
    
    try:
        template = templates.get_template("forgot_password.html")
        content = template.render({
            "request": request, 
            "message": "If an account exists with that email, a reset link has been sent."
        })
        return HTMLResponse(content=content)
    except Exception as e:
        import traceback
        return HTMLResponse(content=f"Template Error: {e}<br><pre>{traceback.format_exc()}</pre>", status_code=500)

@router.get("/reset-password/{token}", response_class=HTMLResponse)
async def reset_password_page(request: Request, token: str):
    try:
        email = serializer.loads(token, salt="password-reset-salt", max_age=3600)
    except Exception:
        try:
            template = templates.get_template("forgot_password.html")
            content = template.render({
                "request": request, 
                "error": "The reset link is invalid or has expired."
            })
            return HTMLResponse(content=content)
        except Exception as e:
            import traceback
            return HTMLResponse(content=f"Template Error: {e}<br><pre>{traceback.format_exc()}</pre>", status_code=500)
    
    try:
        template = templates.get_template("reset_password.html")
        content = template.render({"request": request, "token": token})
        return HTMLResponse(content=content)
    except Exception as e:
        import traceback
        return HTMLResponse(content=f"Template Error: {e}<br><pre>{traceback.format_exc()}</pre>", status_code=500)

@router.post("/reset-password/{token}")
async def reset_password(
    request: Request,
    token: str,
    password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db)
):
    try:
        email = serializer.loads(token, salt="password-reset-salt", max_age=3600)
    except Exception:
         return templates.TemplateResponse(request=request, name="forgot_password.html", context={
            "error": "The reset link is invalid or has expired."
        })
    
    if password != confirm_password:
        return templates.TemplateResponse(request=request, name="reset_password.html", context={
            "token": token, 
            "error": "Passwords do not match"
        })
    
    user = db.query(models.User).filter(models.User.email == email).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    try:
        user.hashed_password = get_password_hash(password)
        db.commit()
    except Exception as e:
        print(f"Password reset error: {e}")
        db.rollback()
        return templates.TemplateResponse(request=request, name="reset_password.html", context={
            "token": token, 
            "error": "An error occurred. Please try again."
        })
    
    return RedirectResponse(url="/login?message=Password has been successfully reset. Please login.", status_code=status.HTTP_302_FOUND)
