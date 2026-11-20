import pytest

from tests.assertions import assert_error
from tests.conftest import BuildApp


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/nothing"),
        ("POST", "/api/nothing/at/all"),
        ("PUT", "/api/v1"),
        ("PATCH", "/api/x"),
        ("DELETE", "/api/health/extra"),
        ("OPTIONS", "/api/v1/nothing"),
    ],
)
async def test_an_unknown_api_path_answers_a_json_404_with_a_request_id(
    build_app: BuildApp, method: str, path: str
) -> None:
    async with build_app() as (_, client):
        response = await client.request(method, path)

    assert_error(response, 404, "NOT_FOUND")
    assert response.headers["content-type"] == "application/json"
    assert "x-request-id" in response.headers


async def test_a_wrong_method_on_a_real_route_answers_405_with_the_allowed_methods(
    build_app: BuildApp,
) -> None:
    async with build_app() as (_, client):
        response = await client.post("/api/health")

    assert_error(response, 405, "METHOD_NOT_ALLOWED")
    assert response.headers["allow"] == "GET"


async def test_an_unknown_path_outside_the_api_is_also_a_json_404(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        response = await client.get("/nothing")

    assert_error(response, 404, "NOT_FOUND")


async def test_the_api_docs_are_on_in_development(build_app: BuildApp) -> None:
    async with build_app() as (_, client):
        page = await client.get("/api/docs")
        document = await client.get("/api/openapi.json")

    assert page.status_code == 200
    assert "swagger" in page.text.lower()
    assert document.status_code == 200


@pytest.mark.parametrize("path", ["/api/docs", "/api/openapi.json", "/api/redoc"])
async def test_the_api_docs_are_hidden_when_the_setting_is_off(
    build_app: BuildApp, path: str
) -> None:
    async with build_app(api_docs_enabled=False) as (_, client):
        response = await client.get(path)

    assert_error(response, 404, "NOT_FOUND")
