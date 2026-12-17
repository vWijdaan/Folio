"""Local HTTP transport and external refresh for one Folio session."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
from pathlib import Path
import sys
from threading import Event, Thread
from typing import ClassVar, Final, final, override
from urllib.parse import parse_qsl, unquote, urlsplit

from .session import Session, StateError

APP_ROOT: Final = Path(__file__).resolve().parent.parent
DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 3847
_JSON: Final = "application/json; charset=utf-8"


def _fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate request field")
    return fields


def _number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Non-finite JSON number")
    return value


def _file(base: Path, name: str) -> Path:
    """Check the final filename too: a directory's index can itself be a link."""
    relative = Path(unquote(name, errors="strict"))
    if relative.is_absolute() or ".." in relative.parts:
        raise PermissionError("Invalid file path")
    path = base / relative
    if path.is_dir():
        path /= "index.html"
    path = path.resolve()
    if not path.is_relative_to(base):
        raise PermissionError("File outside served directory")
    if not path.is_file():
        raise FileNotFoundError("File not found")
    return path


def _watch(session: Session, stop: Event) -> None:
    while not stop.wait(1.5):
        try:
            session.refresh()
        except (OSError, ValueError, StateError) as error:
            sys.stderr.write(f"Folio refresh failed: {error}\n")


def create_server(
    session: Session,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    app_root: Path = APP_ROOT,
) -> ThreadingHTTPServer:
    """Bind now; watch only while serving. Close the server to join workers."""
    app_root = app_root.resolve()

    @final
    class Server(ThreadingHTTPServer):
        __slots__ = ()
        daemon_threads = False

        @override
        def serve_forever(self, poll_interval: float = 0.5) -> None:
            stop = Event()
            watcher = Thread(
                target=_watch, args=(session, stop), name="folio-vault-watcher"
            )
            watcher.start()
            try:
                ThreadingHTTPServer.serve_forever(self, poll_interval)
            finally:
                stop.set()
                watcher.join()

    @final
    class Handler(BaseHTTPRequestHandler):
        __slots__ = ()
        protocol_version = "HTTP/1.1"
        timeout: ClassVar[float | None] = 3.0
        """Bound idle keep-alive waits so worker threads can finish on shutdown."""

        @override
        def log_message(self, *args: object, **kwargs: object) -> None:
            pass

        def __send(self, status: int, data: bytes, media: str, cache: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            if status >= 400:
                # A rejected request may still have an unread body.
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def __error(self, status: int, message: str) -> None:
            data = json.dumps({"error": message}).encode()
            self.__send(status, data, _JSON, "no-store")

        def __data(self, query: str) -> dict[str, object]:
            lengths = self.headers.get_all("Content-Length", ["0"])
            if "Transfer-Encoding" in self.headers or len(lengths) != 1:
                raise ValueError("Expected a single content length")
            length = int(lengths[0])
            if length < 0 or length > 25 * 1024 * 1024:
                raise ValueError("Invalid payload size")
            data: dict[str, object] = dict(
                parse_qsl(query, keep_blank_values=True, errors="strict")
            )
            if length:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("Incomplete request")
                body: object = json.loads(
                    raw.decode("utf-8"),
                    object_pairs_hook=_fields,
                    parse_constant=_number,
                    parse_float=_number,
                )
                if type(body) is not dict:
                    raise ValueError("Expected JSON object")
                data.update(body)
            for name in ("tab", "activation"):
                value = self.headers.get("X-Folio-" + name)
                if value is not None:
                    data[name] = value
            return data

        def __local(self) -> bool:
            origins = self.headers.get_all("Origin")
            if not origins:
                return True
            authority = self.headers.get("Host", "").lower()
            return authority in ("localhost" + suffix, "127.0.0.1" + suffix) and (
                origins == ["http://" + authority]
            )

        def __static(self, path: str) -> None:
            if path == "/archive":
                self.send_response(301)
                self.send_header("Location", "/archive/index.html")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path in ("/", "/index.html"):
                path = "/static/index.html"
            area, slash, name = path.removeprefix("/").partition("/")
            if not slash:
                raise FileNotFoundError("File not found")
            if area in ("static", "vendor"):
                base = app_root / area
            elif area in ("vault-assets", "archive"):
                base = session.root / ("assets" if area == "vault-assets" else "html")
            else:
                raise FileNotFoundError("File not found")
            target = _file(base, name)
            media = mimetypes.guess_file_type(target)[0] or "application/octet-stream"
            if target.suffix == ".js":
                media = "application/javascript"
            if media.startswith("text/") or media in (
                "application/javascript",
                "application/json",
            ):
                media += "; charset=utf-8"
            cache = "public, max-age=86400" if area == "vendor" else "no-cache"
            self.__send(200, target.read_bytes(), media, cache)

        def __dispatch(self) -> None:
            try:
                parsed = urlsplit(self.path)
                if self.command != "GET" and not self.__local():
                    self.__error(403, "Cross-origin request rejected")
                    return
                if parsed.path.startswith("/api/"):
                    status, data = session.request(
                        self.command, parsed.path, self.__data(parsed.query)
                    )
                    self.__send(status, data, _JSON, "no-store")
                elif self.command == "GET":
                    self.__static(parsed.path)
                else:
                    self.__error(404, "Unknown endpoint")
            except (ValueError, RecursionError, OverflowError) as error:
                self.__error(400, str(error))
            except PermissionError as error:
                self.__error(403, str(error))
            except FileNotFoundError as error:
                self.__error(404, str(error))
            except (StateError, FileExistsError) as error:
                self.__error(409, str(error))
            except ConnectionError:
                # The tab may need to reconcile a write whose reply was lost.
                return
            except OSError as error:
                self.__error(500, str(error))

        do_GET = do_POST = do_PUT = do_DELETE = __dispatch

    server = Server((host, port), Handler)
    suffix = "" if server.server_port == 80 else f":{server.server_port}"
    return server
