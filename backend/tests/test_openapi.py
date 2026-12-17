import json
from pathlib import Path


def test_public_docs_and_schema(client):
    schema = client.get("/openapi.json").json()
    snapshot = Path(__file__).resolve().parents[2] / "openapi.json"
    assert schema == json.loads(snapshot.read_text(encoding="utf-8")), "Run scripts/export_openapi.py"
    for url in ("/docs", "/redoc"):
        response = client.get(url)
        assert response.status_code == 200
        assert "/openapi.json" in response.text
    for path, operations in schema["paths"].items():
        if path.endswith(("/audio", "/download")):
            mime = "audio/wav" if path.endswith("/audio") else "application/zip"
            assert set(operations["get"]["responses"]["200"]["content"]) == {mime}
