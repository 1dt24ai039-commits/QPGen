import os
from pathlib import Path

from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["STORAGE_ROOT"] = "D:/Projects/QPGen/Front-End-Builder/backend/test-storage"

Path("D:/tmp").mkdir(parents=True, exist_ok=True)
Path("D:/Projects/QPGen/Front-End-Builder/backend/test-storage").mkdir(parents=True, exist_ok=True)

from app.main import app

def login(client: TestClient, email: str, password: str) -> str:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def test_teacher_to_hod_review_flow() -> None:
    with TestClient(app) as client:
        teacher_token = login(client, "teacher@dsatm.edu", "Teacher@123")

        generate_response = client.post(
            "/api/v1/papers/generate",
            headers={"Authorization": f"Bearer {teacher_token}"},
            json={
                "subject_id": 1,
                "title": "IAT-1 Question Paper",
                "exam_type": "IAT-1",
                "semester": "5",
                "batch": "2022-26",
                "max_marks": 30,
                "duration_minutes": 90,
                "teaching_department": "AIML",
                "prompt": "Generate a balanced paper for CO1-CO3 with a mix of L1-L4.",
                "rbt_levels": ["L1", "L2", "L3", "L4"],
                "module_numbers": [1, 2, 3, 4],
            },
        )
        assert generate_response.status_code == 200
        paper = generate_response.json()

        submit_response = client.post(
            f"/api/v1/papers/{paper['id']}/submit",
            headers={"Authorization": f"Bearer {teacher_token}"},
        )
        assert submit_response.status_code == 200
        assert submit_response.json()["status"] == "pending_review"

        hod_token = login(client, "hod@dsatm.edu", "Hod@123")
        review_response = client.post(
            f"/api/v1/reviews/{paper['id']}/action",
            headers={"Authorization": f"Bearer {hod_token}"},
            json={"decision": "approved", "comments": "Balanced and ready for exam cell."},
        )
        assert review_response.status_code == 200
        assert review_response.json()["status"] == "approved"

        download_response = client.get(
            f"/api/v1/papers/{paper['id']}/download",
            headers={"Authorization": f"Bearer {hod_token}"},
        )
        assert download_response.status_code == 200
