from app.models import Document, KnowledgeSpace, User
from app.extensions import db


def test_spaces_reject_unprocessed_documents(client, app):
    client.post("/auth/register", data={
        "name": "Space Owner", "email": "processed-only@example.com",
        "password": "long-password-123", "confirm_password": "long-password-123",
    })
    client.post("/spaces/", data={"name": "Processed only"}, follow_redirects=True)
    with app.app_context():
        owner = User.query.filter_by(email="processed-only@example.com").one()
        space = KnowledgeSpace.query.filter_by(owner_id=owner.id).one()
        failed = Document(owner_id=owner.id, original_name="failed.pdf", stored_name="failed.pdf", extension="pdf", size_bytes=10, status="failed")
        db.session.add(failed)
        db.session.commit()
        space_id, failed_id = space.id, failed.id

    response = client.post(f"/spaces/{space_id}/documents", data={"document_id": failed_id})
    assert response.status_code == 404
    with app.app_context():
        assert failed_id not in [document.id for document in db.session.get(KnowledgeSpace, space_id).documents]


def test_spaces_are_owned_and_can_include_only_owned_documents(client, app):
    client.post("/auth/register", data={
        "name": "Space Owner", "email": "owner@example.com",
        "password": "long-password-123", "confirm_password": "long-password-123",
    })
    response = client.post("/spaces/", data={"name": "Research", "description": "Project notes"}, follow_redirects=True)
    assert response.status_code == 200
    assert b"Research" in response.data

    with app.app_context():
        owner = User.query.filter_by(email="owner@example.com").one()
        space = KnowledgeSpace.query.filter_by(owner_id=owner.id).one()
        document = Document(owner_id=owner.id, original_name="notes.txt", stored_name="safe.txt", extension="txt", size_bytes=8, status="completed")
        db.session.add(document)
        db.session.commit()
        document_id, space_id = document.id, space.id

    response = client.post(f"/spaces/{space_id}/documents", data={"document_id": document_id}, follow_redirects=True)
    assert response.status_code == 200
    assert b"notes.txt" in response.data

    client.post("/auth/logout")
    client.post("/auth/register", data={
        "name": "Other Owner", "email": "other@example.com",
        "password": "long-password-123", "confirm_password": "long-password-123",
    })
    assert client.get(f"/spaces/{space_id}").status_code == 404