from app.models import User


def test_application_starts_and_landing_renders(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Make every document" in response.data


def test_register_login_and_post_logout(client):
    registration = client.post("/auth/register", data={
        "name": "Avery Reader",
        "email": "avery@example.com",
        "password": "long-password-123",
        "confirm_password": "long-password-123",
    }, follow_redirects=True)
    assert registration.status_code == 200
    assert b"Welcome back" in registration.data

    logout = client.post("/auth/logout", follow_redirects=True)
    assert logout.status_code == 200
    assert b"You have been signed out" in logout.data

    login = client.post("/auth/login", data={
        "email": "AVERY@example.com",
        "password": "long-password-123",
    }, follow_redirects=True)
    assert login.status_code == 200
    assert b"Welcome back" in login.data


def test_duplicate_registration_is_rejected(client, app):
    client.post("/auth/register", data={
        "name": "Avery Reader", "email": "avery@example.com",
        "password": "long-password-123", "confirm_password": "long-password-123",
    })
    client.post("/auth/logout")
    response = client.post("/auth/register", data={
        "name": "Another Reader", "email": "AVERY@example.com",
        "password": "long-password-456", "confirm_password": "long-password-456",
    })
    assert response.status_code == 200
    with app.app_context():
        assert User.query.count() == 1