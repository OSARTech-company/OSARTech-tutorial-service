from app import app


def test_public_pages_load():
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200
    assert client.get("/forgot-password").status_code == 200


def test_password_reset_page_rejects_bad_token():
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = app.test_client()
    response = client.get("/reset-password/invalid-token", follow_redirects=True)
    assert response.status_code == 200
    assert b"Reset link is invalid or expired" in response.data


def test_forgot_password_page_does_not_render_reset_link():
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = app.test_client()
    response = client.post("/forgot-password", data={"email": "nobody@example.com"}, follow_redirects=True)
    assert response.status_code == 200
    assert b"Development reset link" not in response.data


def test_chunk_complete_rejects_non_numeric_tutorial_id():
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = app.test_client()
    login_response = client.post(
        "/login",
        data={"username": "osartech3@gmail.com", "password": "osartech2026"},
        follow_redirects=True
    )
    assert login_response.status_code == 200

    response = client.post(
        "/admin/videos/chunk/complete",
        data={
            "tutorial_id": "abc",
            "upload_id": "u1",
            "filename": "clip.mp4",
            "total_chunks": "1",
            "title": "t",
            "language": "Python",
            "sort_order": "0"
        }
    )
    assert response.status_code == 400
    assert response.is_json
    assert response.get_json().get("error") == "invalid tutorial_id"


def test_media_health_endpoint_for_super_admin():
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = app.test_client()
    login_response = client.post(
        "/login",
        data={"username": "osartech3@gmail.com", "password": "osartech2026"},
        follow_redirects=True
    )
    assert login_response.status_code == 200

    response = client.get("/admin/health/media")
    assert response.status_code in (200, 503)
    assert response.is_json
    payload = response.get_json()
    assert "ffprobe" in payload
    assert "paths" in payload
