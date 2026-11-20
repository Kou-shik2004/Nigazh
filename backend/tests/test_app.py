"""The app factory and its lifespan: every setting reaches the thing it configures."""

import asyncio

from anyio import to_thread

from tests.support import make_settings, running


async def test_thread_pool_size_reaches_anyio() -> None:
    async with running(make_settings(thread_pool_size=17)):
        assert to_thread.current_default_thread_limiter().total_tokens == 17


async def test_thread_pool_is_put_back_after_shutdown() -> None:
    async with running(make_settings(thread_pool_size=17)):
        pass

    assert to_thread.current_default_thread_limiter().total_tokens == 40


async def test_event_loop_debug_is_on_in_development() -> None:
    async with running(make_settings(environment="development")):
        assert asyncio.get_running_loop().get_debug() is True

    assert asyncio.get_running_loop().get_debug() is False


async def test_event_loop_debug_is_off_in_test() -> None:
    async with running(make_settings(environment="test")):
        assert asyncio.get_running_loop().get_debug() is False
