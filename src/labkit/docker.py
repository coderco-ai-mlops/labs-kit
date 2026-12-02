"""Helpers for checks on the docker machine (lab.toml: machine = "docker").

They read Docker's state straight from the Engine API on /var/run/docker.sock, the same API the `docker` command
uses. Each call is one small request, so a check takes a few hundredths of a second, where the `docker` command
needs about half a second just to start. Checks run as root, so they can read the socket.

    from labkit import CheckFail, check
    from labkit.docker import engine

    @check("A container named web is running nginx")
    def _(lab):
        c = engine().container("web")          # what `docker inspect web` shows, or None
        if not c or not c["State"]["Running"]:
            raise CheckFail(...)

What there is (names as the member types them; None when there is no such thing):
    containers(all=False)   `docker ps` (all=True: `docker ps -a`), as the API's summaries
    container(name)         `docker inspect <container>`
    images(), image(ref)    `docker images`, `docker image inspect <ref>`
    history(ref)            `docker history <ref>`: each layer's CreatedBy (the Dockerfile instruction)
    networks(), network(name), volumes(), volume(name)
    logs(name, tail=None)   `docker logs` as text, stdout and stderr together
    read_file(name, path)   a file inside a container (running or not), as text
    changes(name)           `docker diff`: [{"Path": ..., "Kind": 0 changed, 1 added, 2 deleted}]
    top(name)               `docker top`: the container's processes, as lists of columns
    published(c)            a container's published ports: {"80/tcp": ["8080"]}
    fetch(port, path="/")   an HTTP GET to localhost:<port>: (status, body), or None if nothing answers
    registry_tags(repo)     the tags of a repository in the practice registry on localhost:5000
"""

import http.client
import io
import json
import socket
import tarfile
import urllib.parse

from labkit.checks import CheckFail

SOCKET = "/var/run/docker.sock"
NOT_RUNNING = ("Docker is not answering on this machine. If you stopped it, start it again with "
               "`sudo rc-service docker start`, then press Check.")


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._path)
        self.sock = sock


class Engine:
    def __init__(self, sock: str = SOCKET, timeout: float = 20):
        self.sock, self.timeout = sock, timeout

    def request(self, endpoint: str, **query) -> tuple:
        """GET an endpoint of the Engine API: (status, body bytes). Fails the check plainly if Docker is not running."""
        query = {k: (json.dumps(v) if isinstance(v, dict) else v) for k, v in query.items() if v is not None}
        url = endpoint + ("?" + urllib.parse.urlencode(query) if query else "")
        conn = _UnixConnection(self.sock, self.timeout)
        try:
            conn.request("GET", url)
            r = conn.getresponse()
            return r.status, r.read()
        except (FileNotFoundError, ConnectionRefusedError, socket.timeout, TimeoutError):
            raise CheckFail(NOT_RUNNING)
        finally:
            conn.close()

    def json(self, endpoint: str, **query):
        """The API's JSON answer, or None when the thing asked for does not exist (404)."""
        status, body = self.request(endpoint, **query)
        if status == 404:
            return None
        if status >= 400:
            raise CheckFail(f"Docker answered {status} to {endpoint}: {body.decode(errors='replace')[:200]}")
        return json.loads(body) if body else None

    @staticmethod
    def _q(name: str) -> str:
        return urllib.parse.quote(str(name), safe="")

    # Containers
    def containers(self, all: bool = False, filters: dict | None = None) -> list:
        return self.json("/containers/json", all=1 if all else 0, filters=filters) or []

    def container(self, name: str):
        return self.json(f"/containers/{self._q(name)}/json")

    def logs(self, name: str, tail: int | None = None) -> str:
        c = self.container(name)
        if c is None:
            return ""
        status, body = self.request(f"/containers/{self._q(name)}/logs", stdout=1, stderr=1, tail=tail if tail else "all")
        if c["Config"].get("Tty"):
            return body.decode(errors="replace")
        # Without a terminal the stream is in frames: 8 bytes (stream, 0, 0, 0, size) then the bytes themselves.
        out, at = [], 0
        while at + 8 <= len(body):
            size = int.from_bytes(body[at + 4:at + 8], "big")
            out.append(body[at + 8:at + 8 + size])
            at += 8 + size
        return b"".join(out).decode(errors="replace")

    def read_file(self, name: str, path: str):
        """A file inside a container, as text (None if the container or the file is not there)."""
        status, body = self.request(f"/containers/{self._q(name)}/archive", path=path)
        if status != 200:
            return None
        with tarfile.open(fileobj=io.BytesIO(body)) as tar:
            for member in tar.getmembers():
                if member.isfile():
                    return tar.extractfile(member).read().decode(errors="replace")
        return None

    def changes(self, name: str) -> list:
        return self.json(f"/containers/{self._q(name)}/changes") or []

    def top(self, name: str) -> list:
        status, body = self.request(f"/containers/{self._q(name)}/top")
        return json.loads(body).get("Processes") or [] if status == 200 else []

    # Images, networks, volumes
    def images(self) -> list:
        return self.json("/images/json") or []

    def image(self, ref: str):
        return self.json(f"/images/{self._q(ref)}/json")

    def history(self, ref: str) -> list:
        """`docker history`: the image's layers, newest first, each with the instruction that made it (CreatedBy)."""
        return self.json(f"/images/{self._q(ref)}/history") or []

    def networks(self) -> list:
        return self.json("/networks") or []

    def network(self, name: str):
        return self.json(f"/networks/{self._q(name)}")

    def volumes(self) -> list:
        return (self.json("/volumes") or {}).get("Volumes") or []

    def volume(self, name: str):
        return self.json(f"/volumes/{self._q(name)}")


_engine = None


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = Engine()
    return _engine


def name_of(summary: dict) -> str:
    """A container's name from a containers() entry ("/web" in the API, "web" as the member types it)."""
    names = summary.get("Names") or [""]
    return names[0].lstrip("/")


def published(c: dict) -> dict:
    """A container's published ports, from container(): {"80/tcp": ["8080"]} (host ports, as text)."""
    ports = (c.get("NetworkSettings") or {}).get("Ports") or {}
    return {k: sorted({b["HostPort"] for b in v}) for k, v in ports.items() if v}


def fetch(port: int, path: str = "/", timeout: float = 5):
    """An HTTP GET to localhost:<port>, the same as `curl localhost:<port>`: (status, body text), or None."""
    conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        return r.status, r.read().decode(errors="replace")
    except (OSError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def registry_tags(repo: str) -> list:
    """The tags of a repository in the practice registry (localhost:5000), [] if it has none."""
    got = fetch(5000, f"/v2/{repo}/tags/list")
    if not got or got[0] != 200:
        return []
    return json.loads(got[1]).get("tags") or []
