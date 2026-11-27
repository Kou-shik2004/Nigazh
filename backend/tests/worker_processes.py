"""Real worker and scheduler processes for the tests (ticket 08-01): `python -m src.worker <role>`.

A process is started as production starts it, with only the settings handed to it, and its output
(the JSON log lines) is kept in a file the test reads. Every process of one pytest worker shares
that worker's store database number, and its node name carries the pytest worker's name, so two
pytest workers never answer each other's pings (the pings' channel is shared by every database).
"""

import base64
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import redis
from celery import Celery

from src.core import celery_app
from tests.support import BACKEND, SERVICES, STORE_DB, WORKER, make_settings, settings_env

# The values every test worker runs on (the settings' defaults would make a test minutes long):
# 6 s is above the longest test task (5 s) and short enough for a killed task to run again within
# seconds; the sweep looks every second.
FAST_BROKER = {
    "broker_visibility_timeout_seconds": 6,
    "broker_unacked_restore_interval_seconds": 1,
}


def sender() -> Celery:
    """A Celery app on this pytest worker's broker database, to send tasks and ask workers."""
    return celery_app.build_celery(make_settings(**FAST_BROKER).core)


def store() -> redis.Redis:
    """A plain sync client on this pytest worker's store database (where the test tasks write)."""
    return redis.Redis(
        host=SERVICES.store_host,
        port=SERVICES.store_port,
        db=STORE_DB,
        password=SERVICES.store_password.get_secret_value(),
    )


def queued(queue: str = "default") -> list[dict[str, Any]]:
    """The messages waiting on a queue, oldest first, as kombu wrote them (a list in the store)."""
    return [json.loads(item) for item in reversed(store().lrange(queue, 0, -1))]


def args_of(message: dict[str, Any]) -> list[Any]:
    """The positional arguments in a queued message: its body is `[args, kwargs, embed]`, base64."""
    args: list[Any] = json.loads(base64.b64decode(message["body"]))[0]
    return args


def wait_until[T](
    read: Callable[[], T], done: Callable[[T], bool], what: str | Callable[[], str], seconds: float
) -> T:
    """Read until `done` is true. A bounded loop: a break that stops the change from coming fails
    the test in seconds, never hangs the run (lessons/testing.md).

    `what` is read when the wait fails, so a message that holds a process's output shows the
    output at the end of the wait, not the empty file it was when the wait began.
    """
    deadline = time.monotonic() + seconds
    value = read()
    while not done(value):
        assert time.monotonic() < deadline, (
            f"after {seconds} s: {what if isinstance(what, str) else what()}; last seen: {value!r}"
        )
        time.sleep(0.1)
        value = read()
    return value


def notes(key: str) -> list[dict[str, Any]]:
    """What the test tasks wrote under `key`, oldest first."""
    return [json.loads(item) for item in store().lrange(key, 0, -1)]


class Job:
    """One `python -m src.worker <role>` process."""

    def __init__(
        self,
        role: str,
        output: Path,
        *,
        extra_args: tuple[str, ...] = (),
        env: dict[str, str] | None = None,
        plain_name: bool = False,
        name: str | None = None,
        app_tasks: bool = False,
        modules: tuple[str, ...] = (),
        **core: Any,
    ) -> None:
        """`app_tasks`: the worker loads the app's own tasks (job 14). Off by default: the runner's
        tests run with a visibility timeout of 6 s, which `JobTask` refuses for a real task.
        `modules`: only these of the app's task modules. For a test that waits for a redelivery:
        with every module, job 12's 2-minute limit would force a wait of over 2 minutes."""
        self.role = role
        self.output = output
        # Two workers of one role in one test differ by `name`.
        label = name or role
        self.node = f"{label}-{WORKER}@{socket.gethostname()}"
        # Beat has no `--hostname`: its node is `celerybeat@<machine>`.
        if role == "scheduler":
            self.node = f"celerybeat@{socket.gethostname()}"
            hostname_args: tuple[str, ...] = ()
        elif plain_name:
            # The name the container's health check asks for (`general@<machine>`): only the test
            # of that command uses it, so two pytest workers never meet under one name.
            self.node = f"{role}@{socket.gethostname()}"
            hostname_args = ("--include=tests.celery_tasks",)
        else:
            hostname_args = (f"--hostname={label}-{WORKER}@%h", "--include=tests.celery_tasks")
        without_tasks = () if app_tasks else ("--no-task-modules",)
        if modules:
            # Celery reads one `--include`, so the lists are joined.
            hostname_args = tuple(
                ",".join([arg, *modules]) if arg.startswith("--include=") else arg
                for arg in hostname_args
            )
        self._command = [
            sys.executable,
            "-m",
            "src.worker",
            role,
            *without_tasks,
            *hostname_args,
            *extra_args,
        ]
        base = {k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
        self._env = base | settings_env(log_format="json", **(FAST_BROKER | core)) | (env or {})
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> Job:
        with self.output.open("wb") as out:
            # Its own session, so a test can kill the whole process group: a hard kill that leaves
            # the pool's children running would keep working on the task.
            self.process = subprocess.Popen(
                self._command,
                cwd=BACKEND,
                env=self._env,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        return self

    def wait_until_it_answers(self, seconds: float = 30) -> Job:
        """Until the process answers a ping, as the container's health check asks (3.14)."""
        app = sender()
        try:
            wait_until(
                lambda: (
                    self.exit_code() is None
                    and app.control.inspect(destination=[self.node], timeout=1).ping()
                ),
                bool,
                lambda: f"{self.node} answers a ping; its output:\n{self.text()}",
                seconds,
            )
        finally:
            app.close()
        return self

    def inspect(self) -> Any:
        return sender().control.inspect(destination=[self.node], timeout=5)

    def exit_code(self) -> int | None:
        assert self.process is not None
        return self.process.poll()

    def stop(self, seconds: float = 30) -> int:
        """SIGTERM, as `docker stop` sends it; the exit code."""
        assert self.process is not None
        self.process.send_signal(signal.SIGTERM)
        return self.process.wait(timeout=seconds)

    def kill(self) -> None:
        """A hard kill of the process and its children (the pool's processes)."""
        assert self.process is not None
        os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=10)

    def text(self) -> str:
        return self.output.read_text(errors="replace")

    def lines(self) -> list[dict[str, Any]]:
        """The JSON log lines the process wrote (its banner and other plain text are skipped)."""
        found = []
        for line in self.text().splitlines():
            if line.startswith("{"):
                try:
                    found.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return found

    def task_lines(self, key: str) -> list[dict[str, Any]]:
        """Every line of the task run whose `tests.say` call was given `key`."""
        ids = {line["task_id"] for line in self.lines() if line.get("key") == key}
        return [line for line in self.lines() if line.get("task_id") in ids]

    def close(self) -> None:
        """Leave nothing running: whatever a test did not stop is killed."""
        if self.process is not None and self.process.poll() is None:
            self.kill()
