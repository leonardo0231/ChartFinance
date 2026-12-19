import argparse
import logging
import os
import re
import secrets
import socket
import time
from contextlib import ExitStack, contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Config
from .session import issue_ticket
from .storage import backup


@contextmanager
def process_lock(path: Path, reason: str):
    import msvcrt

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise SystemExit(reason) from exc
        yield


def stop_service(config):
    token_file = config.home / "service.token"
    try:
        token = token_file.read_text(encoding="ascii")
    except FileNotFoundError:
        return
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise SystemExit("The local shutdown token is invalid.")
    try:
        with process_lock(config.home / "service.lock", "The local service is running."):
            if token_file.exists() and token_file.read_text(encoding="ascii") == token:
                token_file.unlink()
            return
    except SystemExit:
        pass
    (config.home / ("stop-" + token)).touch()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            if token_file.read_text(encoding="ascii") != token:
                return
        except FileNotFoundError:
            return
        time.sleep(0.1)
    raise SystemExit("The shutdown request is pending. Check the service log.")


def main():
    parser = argparse.ArgumentParser(prog="chartfinance")
    parser.add_argument("command", choices=["serve", "stop", "ticket", "backup", "restore", "identity", "logs"])
    parser.add_argument("path", nargs="?", type=Path)
    parser.add_argument("--once", action="store_true", help="Show recent service logs and exit.")
    args = parser.parse_args()
    config = Config.from_env()
    if args.command == "logs":
        from .log_monitor import monitor

        monitor(config.home / "logs" / "chartfinance.log", once=args.once)
        return
    if args.command == "identity":
        print(config.instance)
        return
    if args.command == "stop":
        stop_service(config)
        return
    if args.command == "ticket":
        print(issue_ticket(config.home))
        return
    if args.command in {"backup", "restore"} and args.path is None:
        parser.error("Provide a backup file path.")
    if args.command == "backup":
        backup(config.db, args.path)
        return

    already_running = "ChartFinance is already running for this data directory."
    with process_lock(config.home / "service.lock", already_running):
        if args.command == "restore":
            if any(Path(str(config.db) + suffix).exists() for suffix in ("-wal", "-shm")):
                raise SystemExit("Restore into a fresh CF_HOME without SQLite sidecar files.")
            backup(args.path, config.db)
            return
        serve(config)


def serve(config):
    import uvicorn

    from .api import create_app

    with ExitStack() as stack:
        if config.source == "mt5":
            user_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChartFinanceMT5"
            stack.enter_context(process_lock(user_dir / "mt5.lock", "Another ChartFinance process owns the user session's MT5 connection."))
        logs = config.home / "logs"
        logs.mkdir(exist_ok=True)
        handler = RotatingFileHandler(logs / "chartfinance.log", maxBytes=2_000_000, backupCount=4,
                                      encoding="utf-8", delay=True)
        stack.callback(handler.close)
        handler.setFormatter(logging.Formatter("%(asctime)sZ %(levelname)s %(name)s %(message)s"))
        handler.formatter.converter = time.gmtime
        root_logger = logging.getLogger()
        root_logger.addHandler(handler)
        stack.callback(root_logger.removeHandler, handler)
        root_logger.setLevel(logging.INFO)
        http_logger = logging.getLogger("httpx")
        stack.callback(http_logger.setLevel, http_logger.level)
        http_logger.setLevel(logging.WARNING)

        # Bind before opening the database or the terminal so a busy port cannot start another adapter.
        listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind(("127.0.0.1", config.port))
        except OSError as exc:
            logging.getLogger("chartfinance").error("listen_failed port=%s error=%s", config.port, exc)
            raise SystemExit(f"Local port {config.port} is unavailable.") from exc
        token = secrets.token_hex(16)
        token_path = config.home / "service.token"
        request = config.home / ("stop-" + token)
        token_path.write_text(token, encoding="ascii")
        stack.callback(token_path.unlink, missing_ok=True)
        stack.callback(request.unlink, missing_ok=True)

        class LocalServer(uvicorn.Server):
            async def on_tick(self, counter):
                if counter % 5 == 0 and request.is_file():
                    self.should_exit = True
                return await super().on_tick(counter)

        server = LocalServer(uvicorn.Config(
            create_app(config), host="127.0.0.1", port=config.port, access_log=False,
            proxy_headers=False, ws_max_size=32_768, ws_max_queue=16, workers=1,
        ))
        server_logger = logging.getLogger("uvicorn")
        server_logger.addHandler(handler)
        stack.callback(server_logger.removeHandler, handler)
        logging.getLogger("chartfinance").info("service_start source=%s port=%d gateway_key=%s",
                                               config.source, config.port,
                                               "configured" if config.llm_api_key else "missing")
        try:
            server.run(sockets=[listener])
        except Exception:
            logging.getLogger("chartfinance").exception("service_failed")
            raise
        if not server.started:
            logging.getLogger("chartfinance").error("service_startup_failed")
            raise SystemExit(1)


if __name__ == "__main__":
    main()

