import redis.asyncio as redis
import structlog
from redis.exceptions import RedisError

from src.core.config import CoreSettings

logger = structlog.get_logger()


def create_store(url: str, settings: CoreSettings) -> redis.Redis:
    return redis.from_url(
        url,
        socket_connect_timeout=settings.store_connect_timeout_seconds,
        socket_timeout=settings.store_command_timeout_seconds,
    )


async def log_started(name: str, client: redis.Redis) -> None:
    """One start-up line with the values read back from the client and the server's `HELLO`.

    A store that does not answer is not fatal: the app starts degraded (D39).
    """
    kwargs = client.connection_pool.connection_kwargs
    values = {
        "client": name,
        "host": kwargs["host"],
        "port": kwargs["port"],
        "database": kwargs["db"],
        "connect_timeout": kwargs["socket_connect_timeout"],
        "command_timeout": kwargs["socket_timeout"],
    }
    try:
        hello = await client.execute_command("HELLO")  # type: ignore[no-untyped-call]
    except (RedisError, OSError) as error:
        logger.error("client started degraded", **values, kind=type(error).__name__)
        return
    logger.info(
        "client started",
        **values,
        server=hello[b"server"].decode(),
        version=hello[b"version"].decode(),
    )
