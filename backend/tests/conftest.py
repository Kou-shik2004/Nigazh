from collections.abc import Iterator

import pytest
import sentry_sdk


@pytest.fixture(autouse=True)
def no_sentry_after_each_test() -> Iterator[None]:
    """Sentry's client is global to the process; a test that starts it must not leave it on."""
    yield
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)
