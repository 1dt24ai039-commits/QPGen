from __future__ import annotations

import base64
import io
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from docx import Document as DocxDocument
from fastapi import HTTPException, UploadFile, status
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .auth import create_auth_tokens, hash_password, verify_password
from .config import settings
from .models import (
    AuditLog,
    Department,
    Document,
    PaperQuestion,
    PaperReview,
    PaperStatus,
    Question,
    QuestionPaper,
    ReviewDecision,
    Role,
    Subject,
    TeacherSubject,
    User,
)


def authenticate_user(db: Session, email: str, password: str) -> dict[str, str]:
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return create_auth_tokens(user)


def write_audit_log(db: Session, user_id: int | None, action: str, entity: str, entity_id: str | None, details: dict[str, Any]) -> None:
    db.add(AuditLog(user_id=user_id, action=action, entity=entity, entity_id=entity_id, details=details))
    db.commit()


def ensure_subject_access(user: User, subject: Subject, db: Session) -> None:
    if user.role == Role.ADMIN:
        return
    if user.dept_id != subject.dept_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Department access denied")
    if user.role == Role.TEACHER:
        link = db.scalar(
            select(TeacherSubject).where(
                TeacherSubject.teacher_id == user.id,
                TeacherSubject.subject_id == subject.id,
            )
        )
        if link is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Teacher is not assigned to this subject")


import logging

logger = logging.getLogger("app.services")

class OllamaService:
    def __init__(self) -> None:
        self.base_url = settings.ollama_base_url.rstrip("/")
        self.model = settings.ollama_model
        logger.info(f"OllamaService initialized with base_url={self.base_url}, model={self.model}")

    def _call(self, prompt: str, system: str, images: list[str] | None = None) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "system": system,
            "stream": False,
            "format": "json",
        }
        if images:
            payload["images"] = images

        try:
            logger.debug(f"Calling Ollama API at {self.base_url}/api/generate")
            response = httpx.post(f"{self.base_url}/api/generate", json=payload, timeout=45.0)
            response.raise_for_status()
            raw = response.json().get("response", "{}")
            logger.debug(f"Ollama response received: {raw[:100]}...")
            return json.loads(raw)
        except Exception as e:
            logger.error(f"Ollama API call failed: {str(e)}")
            return None

    def extract_questions_from_text(self, text: str) -> list[dict[str, Any]] | None:
        logger.info("Extracting questions from text using AI")
        prompt = (
            "Extract academic questions from the input. Return JSON with a `questions` array. "
            "Each item must include text, marks, bloom_level, difficulty, module_number, course_outcome, and tags."
            f"\n\nINPUT:\n{text[:12000]}"
        )
        system = (
            "You are an academic parser for engineering question banks. "
            "Return only valid JSON. Use bloom levels L1-L6 and concise tags."
        )
        data = self._call(prompt, system)
        if isinstance(data, dict) and isinstance(data.get("questions"), list):
            logger.info(f"Successfully extracted {len(data['questions'])} questions")
            return data["questions"]
        logger.warning("AI extraction failed or returned invalid format")
        return None

    def extract_questions_from_image(self, content: bytes) -> list[dict[str, Any]] | None:
        logger.info("Extracting questions from image using AI Vision")
        encoded = base64.b64encode(content).decode("utf-8")
        prompt = (
            "Read the image and extract academic question bank items. "
            "Return JSON with a `questions` array using the same schema as text extraction."
        )
        system = "You are using LLaMA 3.2 Vision to extract exam questions from uploaded source material."
        data = self._call(prompt, system, images=[encoded])
        if isinstance(data, dict) and isinstance(data.get("questions"), list):
            logger.info(f"Successfully extracted {len(data['questions'])} questions from image")
            return data["questions"]
        logger.warning("AI vision extraction failed")
        return None

    def generate_summary(self, prompt: str, questions: list[Question], max_marks: int) -> str | None:
        logger.info("Generating paper summary using AI")
        question_lines = "\n".join(
            f"- [{question.id}] {question.text} ({question.marks} marks, {question.course_outcome}, {question.bloom_level})"
            for question in questions
        )
        user_prompt = (
            "Summarize the generated paper in 2-3 sentences for a teacher preview. "
            f"Prompt: {prompt}\nTarget marks: {max_marks}\nSelected questions:\n{question_lines}"
        )
        system = "You are an assistant explaining how a question paper matches academic constraints."
        data = self._call(user_prompt, system)
        if isinstance(data, dict) and isinstance(data.get("summary"), str):
            return data["summary"]
        logger.warning("AI summary generation failed")
        return None


ollama_service = OllamaService()


def _guess_bloom_level(text: str) -> str:
    lowered = text.lower()
    mapping = {
        "define": "L1",
        "list": "L1",
        "explain": "L2",
        "describe": "L2",
        "illustrate": "L3",
        "apply": "L3",
        "analyze": "L4",
        "compare": "L4",
        "evaluate": "L5",
        "justify": "L5",
        "design": "L6",
        "develop": "L6",
    }
    for key, value in mapping.items():
        if key in lowered:
            return value
    return "L2"


def _guess_difficulty(marks: int, bloom_level: str) -> str:
    if marks <= 5 and bloom_level in {"L1", "L2"}:
        return "easy"
    if marks >= 10 or bloom_level in {"L5", "L6"}:
        return "hard"
    return "medium"


def _extract_text(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md"}:
        return content.decode("utf-8", errors="ignore")
    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(content))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if suffix == ".docx":
        doc = DocxDocument(io.BytesIO(content))
        return "\n".join(paragraph.text for paragraph in doc.paragraphs)
    if suffix in {".png", ".jpg", ".jpeg"}:
        return ""
    return content.decode("utf-8", errors="ignore")


def _fallback_question_parse(text: str) -> list[dict[str, Any]]:
    candidates = [line.strip(" -\t") for line in re.split(r"\n+", text) if len(line.strip()) > 15]
    questions: list[dict[str, Any]] = []
    for line in candidates:
        clean = re.sub(r"^\d+[\).\s-]*", "", line).strip()
        marks = 10 if len(clean) > 100 else 5
        bloom = _guess_bloom_level(clean)
        questions.append(
            {
                "text": clean,
                "marks": marks,
                "bloom_level": bloom,
                "difficulty": _guess_difficulty(marks, bloom),
                "module_number": 1,
                "course_outcome": "CO1",
                "tags": ["uploaded"],
            }
        )
    return questions[:50]


def parse_uploaded_document(db: Session, user: User, subject_id: int, upload: UploadFile) -> tuple[Document, list[Question], str]:
    subject = db.get(Subject, subject_id)
    if subject is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    ensure_subject_access(user, subject, db)

    content = upload.file.read()
    subject_dir = settings.storage_path / "uploads" / str(subject_id)
    subject_dir.mkdir(parents=True, exist_ok=True)
    saved_path = subject_dir / f"{uuid4().hex}_{upload.filename}"
    saved_path.write_bytes(content)

    suffix = Path(upload.filename or "").suffix.lower()
    parsed_text = _extract_text(upload.filename or "upload.txt", content)

    extracted = None
    ai_mode = "heuristic"
    if suffix in {".png", ".jpg", ".jpeg"}:
        extracted = ollama_service.extract_questions_from_image(content)
        parsed_text = parsed_text or f"Image upload: {upload.filename}"
        ai_mode = "vision" if extracted else "heuristic"
    elif parsed_text.strip():
        extracted = ollama_service.extract_questions_from_text(parsed_text)
        ai_mode = "llm-text" if extracted else "heuristic"

    parsed_questions = extracted or _fallback_question_parse(parsed_text or upload.filename or "Untitled upload")
    if not parsed_questions:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Could not extract questions from file")

    document = Document(
        subject_id=subject.id,
        teacher_id=user.id,
        filename=upload.filename or "upload",
        mime_type=upload.content_type or "application/octet-stream",
        storage_path=str(saved_path),
        parsed_text=parsed_text[:50000],
        upload_status="processed",
    )
    db.add(document)
    db.flush()

    question_rows: list[Question] = []
    for item in parsed_questions:
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        marks = int(item.get("marks", 5))
        bloom = str(item.get("bloom_level", _guess_bloom_level(text))).upper()
        question_rows.append(
            Question(
                subject_id=subject.id,
                teacher_id=user.id,
                source_doc_id=document.id,
                text=text,
                marks=marks,
                course_outcome=str(item.get("course_outcome", "CO1")).upper(),
                bloom_level=bloom,
                difficulty=str(item.get("difficulty", _guess_difficulty(marks, bloom))).lower(),
                module_number=int(item.get("module_number", 1)),
                tags=[str(tag) for tag in item.get("tags", ["uploaded"])],
                is_verified=False,
            )
        )

    db.add_all(question_rows)
    db.commit()
    write_audit_log(db, user.id, "upload_questions", "document", str(document.id), {"filename": document.filename, "count": len(question_rows)})
    return document, question_rows, ai_mode


def create_question(db: Session, user: User, payload: dict[str, Any]) -> Question:
    subject = db.get(Subject, payload["subject_id"])
    if subject is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    ensure_subject_access(user, subject, db)
    question = Question(teacher_id=user.id, is_verified=user.role != Role.TEACHER, **payload)
    db.add(question)
    db.commit()
    db.refresh(question)
    write_audit_log(db, user.id, "create_question", "question", str(question.id), {"subject_id": subject.id})
    return question


def update_question(db: Session, user: User, question_id: int, payload: dict[str, Any]) -> Question:
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found")
    if user.role == Role.TEACHER and question.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owning teacher can edit this question")
    payload["teacher_id"] = question.teacher_id
    for key, value in payload.items():
        setattr(question, key, value)
    db.commit()
    db.refresh(question)
    write_audit_log(db, user.id, "update_question", "question", str(question.id), {"subject_id": question.subject_id})
    return question


def delete_question(db: Session, user: User, question_id: int) -> None:
    question = db.get(Question, question_id)
    if question is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question not found")
    if user.role == Role.TEACHER and question.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owning teacher can delete this question")
    db.delete(question)
    db.commit()
    write_audit_log(db, user.id, "delete_question", "question", str(question_id), {"subject_id": question.subject_id})


def list_questions_for_user(
    db: Session,
    user: User,
    search: str | None,
    subject_id: int | None,
    bloom_level: str | None,
    difficulty: str | None,
) -> list[Question]:
    stmt = select(Question)
    if user.role == Role.TEACHER:
        stmt = stmt.where(Question.teacher_id == user.id)
    elif user.role == Role.HOD and user.dept_id is not None:
        subject_ids = select(Subject.id).where(Subject.dept_id == user.dept_id)
        stmt = stmt.where(Question.subject_id.in_(subject_ids))

    if subject_id:
        stmt = stmt.where(Question.subject_id == subject_id)
    if search:
        stmt = stmt.where(Question.text.ilike(f"%{search}%"))
    if bloom_level:
        stmt = stmt.where(Question.bloom_level == bloom_level.upper())
    if difficulty:
        stmt = stmt.where(Question.difficulty == difficulty.lower())
    return list(db.scalars(stmt.order_by(Question.created_at.desc())))


def _select_questions(candidates: list[Question], max_marks: int, requested_bloom: set[str], modules: set[int]) -> list[Question]:
    filtered = [
        question
        for question in candidates
        if (not requested_bloom or question.bloom_level in requested_bloom)
        and (not modules or question.module_number in modules)
    ]
    if not filtered:
        filtered = candidates

    grouped: dict[tuple[str, int], list[Question]] = defaultdict(list)
    for question in filtered:
        grouped[(question.course_outcome, question.module_number)].append(question)

    for bucket in grouped.values():
        bucket.sort(key=lambda item: (item.marks, item.created_at), reverse=True)

    selected: list[Question] = []
    total = 0
    seen_ids: set[int] = set()
    for _, bucket in sorted(grouped.items(), key=lambda entry: (entry[0][1], entry[0][0])):
        for question in bucket:
            if question.id in seen_ids:
                continue
            if total + question.marks > max_marks:
                continue
            selected.append(question)
            total += question.marks
            seen_ids.add(question.id)
            break
        if total >= max_marks:
            return selected

    remaining = sorted([question for question in filtered if question.id not in seen_ids], key=lambda item: item.marks)
    while total < max_marks and remaining:
        added = False
        for question in list(remaining):
            if total + question.marks <= max_marks:
                selected.append(question)
                total += question.marks
                remaining.remove(question)
                added = True
                break
        if not added:
            break

    return selected


def generate_paper(db: Session, user: User, payload: dict[str, Any]) -> QuestionPaper:
    subject = db.get(Subject, payload["subject_id"])
    if subject is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    ensure_subject_access(user, subject, db)

    candidates = list(
        db.scalars(
            select(Question)
            .where(Question.subject_id == subject.id)
            .order_by(Question.module_number.asc(), Question.created_at.asc())
        )
    )
    if not candidates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No questions available for this subject")

    selected = _select_questions(
        candidates,
        payload["max_marks"],
        {level.upper() for level in payload.get("rbt_levels", [])},
        set(payload.get("module_numbers", [])),
    )
    if not selected:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Could not assemble a paper from the available questions")

    summary = ollama_service.generate_summary(payload["prompt"], selected, payload["max_marks"]) or (
        f"Generated {len(selected)} questions for {subject.code} using the local selection engine. "
        f"Coverage spans {len({question.course_outcome for question in selected})} course outcomes."
    )

    paper = QuestionPaper(
        subject_id=subject.id,
        teacher_id=user.id,
        title=payload["title"],
        exam_type=payload["exam_type"],
        semester=payload["semester"],
        batch=payload["batch"],
        max_marks=payload["max_marks"],
        duration_minutes=payload["duration_minutes"],
        exam_date=payload.get("exam_date"),
        teaching_department=payload["teaching_department"],
        prompt_used=payload["prompt"],
        ai_config_json={
            "model": settings.ollama_model,
            "rbt_levels": payload.get("rbt_levels", []),
            "module_numbers": payload.get("module_numbers", []),
            "difficulty_distribution": payload.get("difficulty_distribution", {}),
            "co_targets": payload.get("co_targets", {}),
            "allow_ai_rewrite": payload.get("allow_ai_rewrite", False),
        },
        generated_summary=summary,
    )
    db.add(paper)
    db.flush()

    for index, question in enumerate(selected, start=1):
        db.add(
            PaperQuestion(
                paper_id=paper.id,
                question_id=question.id,
                order_index=index,
                section_label="A",
                custom_marks=question.marks,
                question_text_snapshot=question.text,
            )
        )

    db.commit()
    db.refresh(paper)
    write_audit_log(db, user.id, "generate_paper", "paper", str(paper.id), {"subject_id": subject.id, "question_count": len(selected)})
    return paper


def serialize_paper(paper: QuestionPaper) -> dict[str, Any]:
    ordered = sorted(paper.questions, key=lambda item: item.order_index)
    return {
        "id": paper.id,
        "subject_id": paper.subject_id,
        "title": paper.title,
        "exam_type": paper.exam_type,
        "semester": paper.semester,
        "batch": paper.batch,
        "max_marks": paper.max_marks,
        "duration_minutes": paper.duration_minutes,
        "exam_date": paper.exam_date,
        "teaching_department": paper.teaching_department,
        "status": paper.status,
        "prompt_used": paper.prompt_used,
        "generated_summary": paper.generated_summary,
        "created_at": paper.created_at,
        "submitted_at": paper.submitted_at,
        "reviewed_at": paper.reviewed_at,
        "questions": [
            {
                "id": item.id,
                "question_id": item.question_id,
                "order_index": item.order_index,
                "section_label": item.section_label,
                "custom_marks": item.custom_marks,
                "text": item.question_text_snapshot,
            }
            for item in ordered
        ],
    }


def get_paper_or_404(db: Session, paper_id: int) -> QuestionPaper:
    paper = db.scalar(select(QuestionPaper).where(QuestionPaper.id == paper_id))
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")
    return paper


def ensure_paper_access(db: Session, user: User, paper: QuestionPaper) -> None:
    subject = db.get(Subject, paper.subject_id)
    if subject is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper subject missing")
    if user.role == Role.ADMIN:
        return
    if user.role == Role.TEACHER and paper.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Paper ownership required")
    if user.role == Role.HOD and user.dept_id != subject.dept_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Department access denied")


def list_papers_for_user(db: Session, user: User) -> list[QuestionPaper]:
    stmt = select(QuestionPaper).options(selectinload(QuestionPaper.questions))
    if user.role == Role.TEACHER:
        stmt = stmt.where(QuestionPaper.teacher_id == user.id)
    elif user.role == Role.HOD and user.dept_id is not None:
        subject_ids = select(Subject.id).where(Subject.dept_id == user.dept_id)
        stmt = stmt.where(QuestionPaper.subject_id.in_(subject_ids))
    return list(db.scalars(stmt.order_by(QuestionPaper.created_at.desc())))


def update_paper(db: Session, user: User, paper: QuestionPaper, title: str | None, prompt: str | None, overrides: dict[int, str]) -> QuestionPaper:
    ensure_paper_access(db, user, paper)
    if user.role != Role.TEACHER or paper.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owning teacher can edit this paper")
    if paper.status not in {PaperStatus.DRAFT, PaperStatus.REJECTED}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Paper can no longer be edited")

    if title:
        paper.title = title
    if prompt:
        paper.prompt_used = prompt
    if overrides:
        for item in paper.questions:
            if item.id in overrides:
                item.question_text_snapshot = overrides[item.id]
    db.commit()
    db.refresh(paper)
    write_audit_log(db, user.id, "update_paper", "paper", str(paper.id), {"override_count": len(overrides)})
    return paper


def submit_paper(db: Session, user: User, paper: QuestionPaper) -> QuestionPaper:
    ensure_paper_access(db, user, paper)
    if user.role != Role.TEACHER or paper.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owning teacher can submit this paper")
    paper.status = PaperStatus.PENDING_REVIEW
    paper.submitted_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(paper)
    write_audit_log(db, user.id, "submit_paper", "paper", str(paper.id), {})
    return paper


def review_paper(db: Session, user: User, paper: QuestionPaper, decision: ReviewDecision, comments: str) -> QuestionPaper:
    ensure_paper_access(db, user, paper)
    if user.role not in {Role.HOD, Role.ADMIN}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Review permission required")
    if paper.status != PaperStatus.PENDING_REVIEW:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Paper is not pending review")

    paper.status = PaperStatus.APPROVED if decision == ReviewDecision.APPROVED else PaperStatus.REJECTED
    paper.reviewed_at = datetime.now(timezone.utc)
    db.add(PaperReview(paper_id=paper.id, reviewer_id=user.id, status=decision, comments=comments))
    db.commit()
    db.refresh(paper)
    write_audit_log(db, user.id, "review_paper", "paper", str(paper.id), {"decision": decision, "comments": comments})
    return paper


def export_paper_docx(db: Session, user: User, paper: QuestionPaper) -> Path:
    ensure_paper_access(db, user, paper)
    export_dir = settings.storage_path / "papers"
    export_dir.mkdir(parents=True, exist_ok=True)
    file_path = export_dir / f"paper_{paper.id}.docx"

    doc = DocxDocument()
    doc.add_heading(paper.title, level=1)
    doc.add_paragraph(f"Exam Type: {paper.exam_type}")
    doc.add_paragraph(f"Semester: {paper.semester}    Batch: {paper.batch}")
    doc.add_paragraph(f"Duration: {paper.duration_minutes} minutes    Max Marks: {paper.max_marks}")
    if paper.exam_date:
        doc.add_paragraph(f"Date: {paper.exam_date.isoformat()}")
    doc.add_paragraph(f"Teaching Department: {paper.teaching_department}")
    doc.add_paragraph("")

    for item in sorted(paper.questions, key=lambda record: record.order_index):
        marks = item.custom_marks or 0
        doc.add_paragraph(f"{item.order_index}. {item.question_text_snapshot} ({marks} marks)")

    doc.save(file_path)
    paper.download_path = str(file_path)
    if paper.status == PaperStatus.APPROVED:
        paper.status = PaperStatus.PRINT_READY
    db.commit()
    write_audit_log(db, user.id, "export_paper", "paper", str(paper.id), {"path": str(file_path)})
    return file_path


def delete_paper(db: Session, user: User, paper: QuestionPaper) -> None:
    ensure_paper_access(db, user, paper)
    if user.role == Role.TEACHER and paper.teacher_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owning teacher can delete this paper")
    db.delete(paper)
    db.commit()
    write_audit_log(db, user.id, "delete_paper", "paper", str(paper.id), {})


def create_admin_user(db: Session, actor: User, payload: dict[str, Any]) -> User:
    if db.scalar(select(User).where(User.email == payload["email"])) is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User already exists")
    user = User(
        email=payload["email"],
        full_name=payload["full_name"],
        password_hash=hash_password(payload["password"]),
        role=payload["role"],
        dept_id=payload.get("dept_id"),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    write_audit_log(db, actor.id, "create_user", "user", str(user.id), {"role": user.role})
    return user


def dashboard_stats(db: Session) -> dict[str, Any]:
    return {
        "total_users": db.scalar(select(func.count()).select_from(User)) or 0,
        "total_subjects": db.scalar(select(func.count()).select_from(Subject)) or 0,
        "total_questions": db.scalar(select(func.count()).select_from(Question)) or 0,
        "total_papers": db.scalar(select(func.count()).select_from(QuestionPaper)) or 0,
        "pending_reviews": db.scalar(select(func.count()).select_from(QuestionPaper).where(QuestionPaper.status == PaperStatus.PENDING_REVIEW)) or 0,
        "approved_papers": db.scalar(select(func.count()).select_from(QuestionPaper).where(QuestionPaper.status.in_([PaperStatus.APPROVED, PaperStatus.PRINT_READY]))) or 0,
        "ai_model": settings.ollama_model,
    }


def seed_demo_data(db: Session) -> None:
    if not settings.allow_demo_seed or db.scalar(select(func.count()).select_from(User)):
        return

    dept = Department(name="Artificial Intelligence & Machine Learning", code="AIML")
    db.add(dept)
    db.flush()

    subjects = [
        Subject(dept_id=dept.id, name="Machine Learning", code="21AI51", semester=5, credits=4, max_marks=50),
        Subject(dept_id=dept.id, name="Deep Learning", code="21AI52", semester=5, credits=4, max_marks=50),
        Subject(dept_id=dept.id, name="Natural Language Processing", code="21AI53", semester=6, credits=4, max_marks=50),
    ]
    db.add_all(subjects)
    db.flush()

    teacher = User(
        email="teacher@dsatm.edu",
        full_name="Dr. Asha Rao",
        password_hash=hash_password("Teacher@123"),
        role=Role.TEACHER,
        dept_id=dept.id,
    )
    hod = User(
        email="hod@dsatm.edu",
        full_name="Prof. Vinay Kumar",
        password_hash=hash_password("Hod@123"),
        role=Role.HOD,
        dept_id=dept.id,
    )
    admin = User(
        email="admin@dsatm.edu",
        full_name="System Administrator",
        password_hash=hash_password("Admin@123"),
        role=Role.ADMIN,
        dept_id=dept.id,
    )
    db.add_all([teacher, hod, admin])
    db.flush()

    db.add_all([TeacherSubject(teacher_id=teacher.id, subject_id=subject.id) for subject in subjects])

    # Distribute questions across all subjects
    for i, subject in enumerate(subjects):
        # Different sets of questions for each subject
        if i == 0: # Machine Learning
            subject_questions = [
                ("Explain overfitting in machine learning and methods to avoid it.", 5, "CO1", "L2", "easy", 1),
                ("Apply gradient descent to update model parameters for a simple regression problem.", 10, "CO2", "L3", "medium", 2),
                ("Compare supervised, unsupervised, and reinforcement learning with suitable examples.", 5, "CO1", "L4", "medium", 1),
                ("Analyze bias-variance trade-off in model generalization.", 10, "CO3", "L4", "medium", 2),
                ("Define precision, recall, and F1-score with an example confusion matrix.", 5, "CO1", "L1", "easy", 1),
                ("Illustrate K-Means clustering with a worked example.", 10, "CO2", "L3", "medium", 4),
            ]
        elif i == 1: # Deep Learning
            subject_questions = [
                ("Design a CNN pipeline for image classification using a real-world dataset.", 10, "CO3", "L6", "hard", 3),
                ("Evaluate the impact of regularization methods in deep learning models.", 10, "CO4", "L5", "hard", 4),
                ("Explain the vanishing gradient problem and how LSTMs solve it.", 10, "CO2", "L2", "medium", 2),
                ("Describe the architecture of a GAN and its training process.", 10, "CO5", "L2", "medium", 5),
                ("Implement a simple neural network from scratch using NumPy.", 10, "CO1", "L3", "medium", 1),
            ]
        else: # NLP
            subject_questions = [
                ("Describe the architecture of a Transformer and its role in NLP tasks.", 10, "CO2", "L2", "medium", 3),
                ("Explain the concept of word embeddings like Word2Vec and GloVe.", 5, "CO1", "L2", "easy", 1),
                ("Formulate a solution for Named Entity Recognition using Bi-LSTM.", 10, "CO4", "L3", "hard", 4),
                ("Compare traditional NLP methods with modern LLM-based approaches.", 10, "CO5", "L4", "medium", 5),
                ("Outline the steps in a typical text preprocessing pipeline.", 5, "CO1", "L1", "easy", 1),
            ]

        for text, marks, co, bloom, difficulty, module in subject_questions:
            db.add(
                Question(
                    subject_id=subject.id,
                    teacher_id=teacher.id,
                    text=text,
                    marks=marks,
                    course_outcome=co,
                    bloom_level=bloom,
                    difficulty=difficulty,
                    module_number=module,
                    tags=["seed", "aiml"],
                    is_verified=True,
                )
            )
    db.commit()
