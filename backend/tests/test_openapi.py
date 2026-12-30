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


def _walk(node):
    """Yield every dict in a schema fragment (for generic-object checks)."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def test_openapi_documents_every_operation(client):
    schema = client.get("/openapi.json").json()
    declared_tags = {t["name"] for t in schema["tags"]}
    assert declared_tags == {"system", "voices", "generations", "projects", "transcription"}
    assert schema["servers"][0]["url"] == "http://127.0.0.1:8000"

    for path, operations in schema["paths"].items():
        for method, op in operations.items():
            where = f"{method.upper()} {path}"
            assert op.get("summary"), f"missing summary: {where}"
            assert op.get("description"), f"missing description: {where}"
            assert set(op.get("tags", [])) <= declared_tags, f"undeclared tag: {where}"
            # No response may fall back to a bare untyped JSON object.
            for code, response in op["responses"].items():
                content = response.get("content", {}).get("application/json", {})
                node = content.get("schema", {})
                for sub in _walk(node):
                    assert sub.get("additionalProperties") is not True or "$ref" in sub, (
                        f"untyped object response {code}: {where}"
                    )
                    if sub.get("type") == "array" and "items" in sub:
                        assert sub["items"] != {"additionalProperties": True, "type": "object"}, (
                            f"untyped array response {code}: {where}"
                        )


def test_openapi_schemas_are_detailed(client):
    schema = client.get("/openapi.json").json()
    components = schema["components"]["schemas"]

    for name in (
        "GenerationResponse", "GenerationParams", "HistoryResponse",
        "VoiceResponse", "VoiceReferenceResponse", "CharacterResponse",
        "LineResponse", "ProjectDetailResponse", "ProjectSummaryResponse",
        "ProjectExportResponse", "ProjectGenerateResponse", "OptionsResponse",
        "ModelInfo", "HealthResponse", "SystemStatusResponse",
        "WorkerLogResponse", "LoadModelResponse", "ErrorResponse", "DeleteResult",
        "TranscriptionResponse", "TranscriptionSegment", "WordTimestamp",
        "STTModelInfo", "STTLanguageInfo",
    ):
        assert name in components, f"missing component schema: {name}"
        props = components[name]["properties"]
        assert all("description" in p or "$ref" in str(p) for p in props.values()), name

    def ref_of(prop):
        if "$ref" in prop:
            return prop["$ref"]
        return prop["anyOf"][0]["$ref"]

    generation = components["GenerationResponse"]["properties"]
    for field in ("duration_sec", "rtf", "tokens", "effective_instruction", "peak_rss_mb", "seed", "finished_at"):
        assert field in generation, field
    assert ref_of(generation["params"]) == "#/components/schemas/GenerationParams"
    assert generation["status"]["enum"] == ["queued", "generating", "done", "error"]

    params = components["GenerationParams"]["properties"]

    def numeric(prop):  # `float | None` fields nest bounds under anyOf[0]
        return prop.get("minimum", prop["anyOf"][0].get("minimum")), prop.get("maximum", prop["anyOf"][0].get("maximum"))

    assert numeric(params["temperature"]) == (0.05, 2.0)
    assert numeric(params["max_new_tokens"]) == (32, 4096)
    assert numeric(params["seed"])[1] == 2147483647

    detail = components["ProjectDetailResponse"]["properties"]

    def items_ref(prop):  # `list[X] | None` nests the array schema under anyOf[0]
        array_schema = prop.get("items") and prop or prop["anyOf"][0]
        return array_schema["items"]["$ref"]

    assert items_ref(detail["lines"]) == "#/components/schemas/LineResponse"
    assert items_ref(detail["characters"]) == "#/components/schemas/CharacterResponse"
    assert items_ref(detail["exports"]) == "#/components/schemas/ProjectExportResponse"
    assert ref_of(components["LineResponse"]["properties"]["current_generation"]) == (
        "#/components/schemas/GenerationResponse"
    )

    # Documented errors: shared {detail} body on the operations that raise them.
    def codes(path, method):
        return schema["paths"][path][method]["responses"]

    err_ref = {"$ref": "#/components/schemas/ErrorResponse"}
    post_gen = codes("/api/generations", "post")
    assert post_gen["400"]["content"]["application/json"]["schema"] == err_ref
    assert codes("/api/system/load-model", "post")["409"]["content"]["application/json"]["schema"] == err_ref
    assert "409" in codes("/api/generations/{gen_id}", "delete")
    assert "404" in codes("/api/generations/{gen_id}", "get")

    # STT surface: upload + by-reference/generation transcription.
    for path in ("/api/transcribe", "/api/references/{ref_id}/transcribe", "/api/generations/{gen_id}/transcribe"):
        assert "post" in schema["paths"][path], f"POST {path} missing from schema"
        assert "413" in codes(path, "post") or "400" in codes(path, "post")
    seg = components["TranscriptionSegment"]["properties"]
    assert items_ref(seg["words"]) == "#/components/schemas/WordTimestamp"
    mode = components["TranscriptionResponse"]["properties"]["alignment_mode"]
    assert mode.get("enum", mode["anyOf"][0].get("enum")) == ["recognition", "forced"]
    assert "start" in components["WordTimestamp"]["properties"]

    # Flexible-API surface: cancel + singleton/subresource GETs are documented.
    for path, method in (
        ("/api/generations/{gen_id}/cancel", "post"),
        ("/api/references/{ref_id}", "get"),
        ("/api/voices/{voice_id}/references", "get"),
        ("/api/characters/{char_id}", "get"),
        ("/api/lines/{line_id}", "get"),
        ("/api/exports/{export_id}", "get"),
        ("/api/projects/{project_id}/characters", "get"),
        ("/api/projects/{project_id}/lines", "get"),
        ("/api/projects/{project_id}/exports", "get"),
    ):
        assert method in schema["paths"][path], f"{method.upper()} {path} missing from schema"

    # Long-poll + search/filter parameters are advertised.
    gen_params = {p["name"] for p in schema["paths"]["/api/generations"]["get"]["parameters"]}
    assert {"q", "line_id", "model_id", "limit", "offset"} <= gen_params
    one_params = {p["name"] for p in schema["paths"]["/api/generations/{gen_id}"]["get"]["parameters"]}
    assert "wait_seconds" in one_params
