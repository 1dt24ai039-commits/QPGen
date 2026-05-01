from __future__ import annotations
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("app")

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .auth import create_auth_tokens, decode_token, get_current_user, require_roles
from .config import settings
from .database import Base, engine, get_db, SessionLocal
from .models import AuditLog, Department, PaperStatus, QuestionPaper, Role, Subject, User
from .schemas import (
    AdminUserCreate,
    AuditLogResponse,
    DashboardResponse,
    GeneratePaperRequest,
    LoginRequest,
    PaperResponse,
    PaperUpdateRequest,
    QuestionCreate,
    QuestionResponse,
    RefreshRequest,
    ReviewActionRequest,
    SubjectResponse,
    TokenResponse,
    UploadResponse,
    UserSummary,
)
from .services import (
    authenticate_user,
    create_admin_user,
    create_question,
    dashboard_stats,
    delete_paper,
    delete_question,
    ensure_paper_access,
    export_paper_docx,
    generate_paper,
    get_paper_or_404,
    list_papers_for_user,
    list_questions_for_user,
    parse_uploaded_document,
    review_paper,
    seed_demo_data,
    serialize_paper,
    submit_paper,
    update_question,
    update_paper,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        seed_demo_data(session)
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok", "model": settings.ollama_model}


@app.post("/api/v1/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> dict[str, str]:
    return authenticate_user(db, payload.email, payload.password)


@app.post("/api/v1/auth/refresh", response_model=TokenResponse)
def refresh_token(payload: RefreshRequest, db: Session = Depends(get_db)) -> dict[str, str]:
    decoded = decode_token(payload.refresh_token)
    if decoded.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    user = db.get(User, int(decoded["sub"]))
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User unavailable")
    return create_auth_tokens(user)


@app.get("/api/v1/users/me", response_model=UserSummary)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    dept_name = None
    if user.dept_id:
        department = db.get(Department, user.dept_id)
        dept_name = department.name if department else None
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "dept_id": user.dept_id,
        "department_name": dept_name,
    }


@app.get("/api/v1/subjects", response_model=list[SubjectResponse])
def subjects(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    stmt = select(Subject).options(selectinload(Subject.department))
    if user.role != Role.ADMIN and user.dept_id is not None:
        stmt = stmt.where(Subject.dept_id == user.dept_id)
    return [
        {
            "id": subject.id,
            "code": subject.code,
            "name": subject.name,
            "semester": subject.semester,
            "dept_id": subject.dept_id,
            "department_name": subject.department.name,
        }
        for subject in db.scalars(stmt.order_by(Subject.semester, Subject.name))
    ]


@app.post("/api/v1/questions", response_model=QuestionResponse)
def add_question(
    payload: QuestionCreate,
    user: User = Depends(require_roles(Role.TEACHER, Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> QuestionResponse:
    return create_question(db, user, payload.model_dump())


@app.post("/api/v1/questions/upload", response_model=UploadResponse)
def upload_question_bank(
    subject_id: int,
    file: UploadFile = File(...),
    user: User = Depends(require_roles(Role.TEACHER, Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    document, questions, ai_mode = parse_uploaded_document(db, user, subject_id, file)
    return {
        "document_id": document.id,
        "extracted_questions": len(questions),
        "filename": document.filename,
        "ai_mode": ai_mode,
    }


@app.get("/api/v1/questions", response_model=list[QuestionResponse])
def list_questions(
    search: str | None = None,
    subject_id: int | None = None,
    bloom_level: str | None = None,
    difficulty: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[QuestionResponse]:
    return list_questions_for_user(db, user, search, subject_id, bloom_level, difficulty)


@app.put("/api/v1/questions/{question_id}", response_model=QuestionResponse)
def edit_question(
    question_id: int,
    payload: QuestionCreate,
    user: User = Depends(require_roles(Role.TEACHER, Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> QuestionResponse:
    return update_question(db, user, question_id, payload.model_dump())


@app.delete("/api/v1/questions/{question_id}", status_code=200, response_class=Response)
def remove_question(
    question_id: int,
    user: User = Depends(require_roles(Role.TEACHER, Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> None:
    delete_question(db, user, question_id)


@app.post("/api/v1/papers/generate", response_model=PaperResponse)
def create_paper(
    payload: GeneratePaperRequest,
    user: User = Depends(require_roles(Role.TEACHER, Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    paper = generate_paper(db, user, payload.model_dump())
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper.id))
    return serialize_paper(paper)


@app.get("/api/v1/papers", response_model=list[PaperResponse])
def list_papers(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    return [serialize_paper(paper) for paper in list_papers_for_user(db, user)]


@app.get("/api/v1/papers/{paper_id}/preview", response_model=PaperResponse)
def preview_paper(paper_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    ensure_paper_access(db, user, paper)
    return serialize_paper(paper)


@app.put("/api/v1/papers/{paper_id}", response_model=PaperResponse)
def edit_paper(
    paper_id: int,
    payload: PaperUpdateRequest,
    user: User = Depends(require_roles(Role.TEACHER, Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    paper = update_paper(db, user, paper, payload.title, payload.prompt, payload.question_text_overrides)
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper.id))
    return serialize_paper(paper)


@app.post("/api/v1/papers/{paper_id}/submit", response_model=PaperResponse)
def submit_paper_for_review(
    paper_id: int,
    user: User = Depends(require_roles(Role.TEACHER)),
    db: Session = Depends(get_db),
) -> dict:
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    paper = submit_paper(db, user, paper)
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper.id))
    return serialize_paper(paper)


@app.get("/api/v1/reviews/pending", response_model=list[PaperResponse])
def pending_reviews(
    user: User = Depends(require_roles(Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> list[dict]:
    stmt = select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.status == PaperStatus.PENDING_REVIEW)
    if user.role == Role.HOD and user.dept_id is not None:
        subject_ids = select(Subject.id).where(Subject.dept_id == user.dept_id)
        stmt = stmt.where(QuestionPaper.subject_id.in_(subject_ids))
    return [serialize_paper(paper) for paper in db.scalars(stmt.order_by(QuestionPaper.submitted_at.desc()))]


@app.post("/api/v1/reviews/{paper_id}/action", response_model=PaperResponse)
def take_review_action(
    paper_id: int,
    payload: ReviewActionRequest,
    user: User = Depends(require_roles(Role.HOD, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    paper = review_paper(db, user, paper, payload.decision, payload.comments)
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper.id))
    return serialize_paper(paper)


@app.get("/api/v1/papers/{paper_id}/download")
def download_paper(
    paper_id: int,
    user: User = Depends(require_roles(Role.HOD, Role.ADMIN, Role.TEACHER)),
    db: Session = Depends(get_db),
) -> FileResponse:
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    path = export_paper_docx(db, user, paper)
    return FileResponse(path, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document", filename=path.name)


@app.delete("/api/v1/papers/{paper_id}", status_code=200, response_class=Response)
def remove_paper(
    paper_id: int,
    user: User = Depends(require_roles(Role.TEACHER, Role.ADMIN)),
    db: Session = Depends(get_db),
) -> None:
    paper = db.scalar(select(QuestionPaper).options(selectinload(QuestionPaper.questions)).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    delete_paper(db, user, paper)


@app.post("/api/v1/admin/users", response_model=UserSummary)
def create_user(
    payload: AdminUserCreate,
    user: User = Depends(require_roles(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    created = create_admin_user(db, user, payload.model_dump())
    dept_name = None
    if created.dept_id:
        department = db.get(Department, created.dept_id)
        dept_name = department.name if department else None
    return {
        "id": created.id,
        "email": created.email,
        "full_name": created.full_name,
        "role": created.role,
        "dept_id": created.dept_id,
        "department_name": dept_name,
    }


@app.get("/api/v1/admin/audit-logs", response_model=list[AuditLogResponse])
def audit_logs(
    _: User = Depends(require_roles(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(100)))


@app.get("/api/v1/admin/dashboard", response_model=DashboardResponse)
def admin_dashboard(
    _: User = Depends(require_roles(Role.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    return dashboard_stats(db)
