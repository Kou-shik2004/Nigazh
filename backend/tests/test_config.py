import pytest
from pydantic import ValidationError
from sqlalchemy import make_url

from src.core.config import CoreSettings

# A complete environment written out by hand, so no test reads its expected values from the code.
ENV = {
    "CONCERT_CORE_ENVIRONMENT": "development",
    "CONCERT_CORE_RELEASE": "abc1234",
    "CONCERT_CORE_LOG_LEVEL": "INFO",
    "CONCERT_CORE_LOG_FORMAT": "console",
    "CONCERT_CORE_DB__HOST": "db.internal",
    "CONCERT_CORE_DB__PORT": "5433",
    "CONCERT_CORE_DB__NAME": "concert",
    "CONCERT_CORE_DB__MASTER_USER": "concert_master",
    "CONCERT_CORE_DB__MASTER_PASSWORD": "m",
    "CONCERT_CORE_DB__MIGRATION_USER": "concert_migration",
    "CONCERT_CORE_DB__MIGRATION_PASSWORD": "g",
    "CONCERT_CORE_DB__APP_USER": "concert_app",
    "CONCERT_CORE_DB__APP_PASSWORD": "a",
    "CONCERT_CORE_DB__READONLY_USER": "concert_readonly",
    "CONCERT_CORE_DB__READONLY_PASSWORD": "r",
    "CONCERT_CORE_STORE_URL": "redis://:s@store:6379/0",
    "CONCERT_CORE_BROKER_URL": "redis://:s@store:6379/1",
    "CONCERT_CORE_CACHE_URL": "redis://:c@cache:6379/0",
    "CONCERT_CORE_ALLOWED_HOSTS": '["localhost","app"]',
    "CONCERT_CORE_CLIENT_IP_SOURCE": "connection",
    "CONCERT_CORE_API_DOCS_ENABLED": "true",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


def test_settings_read_nested_names_from_the_environment(env: pytest.MonkeyPatch) -> None:
    settings = CoreSettings(_env_file=None)

    assert settings.db.host == "db.internal"
    assert settings.db.port == 5433
    assert settings.db.app_user == "concert_app"
    assert settings.allowed_hosts == ["localhost", "app"]
    assert settings.thread_pool_size == 40  # the decided default (D28)


def test_a_missing_required_setting_stops_start_up_and_names_it(env: pytest.MonkeyPatch) -> None:
    env.delenv("CONCERT_CORE_DB__HOST")

    with pytest.raises(ValidationError, match=r"db\.host"):
        CoreSettings(_env_file=None)


def test_a_malformed_setting_stops_start_up_and_names_it(env: pytest.MonkeyPatch) -> None:
    env.setenv("CONCERT_CORE_DB__PORT", "not-a-port")

    with pytest.raises(ValidationError, match=r"db\.port"):
        CoreSettings(_env_file=None)


def test_database_url_escapes_a_password_with_a_space_at_colon_and_slash(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("CONCERT_CORE_DB__APP_PASSWORD", "p w@:/x")
    settings = CoreSettings(_env_file=None)

    url = settings.db.url("app", driver="asyncpg")

    # @ is %40, : is %3A, / is %2F. SQLAlchemy leaves the space as it is: it survives a parse.
    rendered = url.render_as_string(hide_password=False)
    assert rendered == "postgresql+asyncpg://concert_app:p w%40%3A%2Fx@db.internal:5433/concert"
    assert make_url(rendered).password == "p w@:/x"


def test_database_url_uses_the_role_and_driver_asked_for(env: pytest.MonkeyPatch) -> None:
    settings = CoreSettings(_env_file=None)

    migration = settings.db.url("migration", driver="psycopg")
    readonly = settings.db.url("readonly", driver="asyncpg")

    assert migration.render_as_string(hide_password=False) == (
        "postgresql+psycopg://concert_migration:g@db.internal:5433/concert"
    )
    assert readonly.render_as_string(hide_password=False) == (
        "postgresql+asyncpg://concert_readonly:r@db.internal:5433/concert"
    )


# --- The production check: refuses to start, naming the setting ---

S32 = "k3Jd9xQ2mVb7LpZ4wRt8YcNa5HfUe6Gs"  # 32 random characters, written out by hand
assert len(S32) == 32

PRODUCTION_ENV = {
    "CONCERT_CORE_ENVIRONMENT": "production",
    "CONCERT_CORE_DB__MASTER_PASSWORD": S32,
    "CONCERT_CORE_DB__MIGRATION_PASSWORD": S32[::-1],
    "CONCERT_CORE_DB__APP_PASSWORD": S32.swapcase(),
    "CONCERT_CORE_DB__READONLY_PASSWORD": S32[1:] + "Q",
    "CONCERT_CORE_STORE_URL": f"redis://:{S32}@store:6379/0",
    "CONCERT_CORE_BROKER_URL": f"redis://:{S32}@store:6379/1",
    "CONCERT_CORE_CACHE_URL": f"redis://:{S32[::-1]}@cache:6379/0",
    "CONCERT_CORE_ALLOWED_HOSTS": '["concert.example.org"]',
    "CONCERT_CORE_CLIENT_IP_SOURCE": "cloudfront",
    "CONCERT_CORE_API_DOCS_ENABLED": "false",
}


@pytest.fixture
def production_env(env: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key, value in PRODUCTION_ENV.items():
        env.setenv(key, value)
    return env


def test_a_correct_production_environment_starts(production_env: pytest.MonkeyPatch) -> None:
    settings = CoreSettings(_env_file=None)

    assert settings.environment == "production"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CONCERT_CORE_DB__APP_PASSWORD", ""),
        ("CONCERT_CORE_DB__APP_PASSWORD", "changeme" * 5),
        ("CONCERT_CORE_DB__APP_PASSWORD", S32[:31]),
        ("CONCERT_CORE_DB__MASTER_PASSWORD", S32[:31]),
        ("CONCERT_CORE_DB__MIGRATION_PASSWORD", "dev-migration-password-" + S32),
        ("CONCERT_CORE_DB__READONLY_PASSWORD", S32[:31]),
        ("CONCERT_CORE_STORE_URL", "redis://:short@store:6379/0"),
        ("CONCERT_CORE_STORE_URL", "redis://store:6379/0"),
        ("CONCERT_CORE_BROKER_URL", f"redis://:{S32[:31]}@store:6379/1"),
        ("CONCERT_CORE_CACHE_URL", "redis://:dev-cache-password@cache:6379/0"),
        ("CONCERT_CORE_DB__APP_USER", "postgres"),
        ("CONCERT_CORE_DB__MIGRATION_USER", "postgres"),
        ("CONCERT_CORE_DB__APP_USER", "concert_migration"),
        ("CONCERT_CORE_API_DOCS_ENABLED", "true"),
        ("CONCERT_CORE_CLIENT_IP_SOURCE", "connection"),
        ("CONCERT_CORE_ALLOWED_HOSTS", '["*"]'),
        ("CONCERT_CORE_ALLOWED_HOSTS", '["concert.example.org","*"]'),
    ],
)
def test_production_refuses_to_start_and_names_the_setting(
    production_env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    production_env.setenv(name, value)

    with pytest.raises(ValidationError, match=name):
        CoreSettings(_env_file=None)


def test_production_accepts_a_secret_of_exactly_32_characters(
    production_env: pytest.MonkeyPatch,
) -> None:
    production_env.setenv("CONCERT_CORE_DB__APP_PASSWORD", S32)

    CoreSettings(_env_file=None)


def test_development_accepts_short_placeholder_secrets_and_docs(env: pytest.MonkeyPatch) -> None:
    env.setenv("CONCERT_CORE_DB__APP_PASSWORD", "dev-app-password")

    CoreSettings(_env_file=None)
