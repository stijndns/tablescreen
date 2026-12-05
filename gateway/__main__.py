"""
python -m gateway [options] — Start the gateway (see --help).
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys

import uvicorn

from . import settings as gateway_settings
from .accounts import AccountStore
from .bridge_client import BridgeClient
from .intros import Intros
from .web import create_app


def lan_addresses() -> list[str]:
    """This machine's IPv4 addresses other than loopback, to print the
    webapp's links."""
    found = set()
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))      # TEST-NET-1: nothing is sent
            found.add(probe.getsockname()[0])
        except OSError:
            pass
    return sorted(a for a in found if not a.startswith("127."))


def main() -> None:
    settings = gateway_settings.parse()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        datefmt="%H:%M:%S")
    log = logging.getLogger("gateway")

    if not settings.cert_file.exists() or not settings.key_file.exists():
        sys.exit(f"No certificate in {settings.cert_file} / {settings.key_file}:"
                 f" make one first with 'python tools/make_cert.py new'.")
    accounts = AccountStore(settings.accounts_file)
    if not accounts.exists():
        sys.exit(f"No accounts in {settings.accounts_file}: prepare them first with"
                 f" 'python tools/prepare_accounts.py <name>:<role> …'.")
    accounts.create()                   # tables a newer gateway added, if any
    purged = accounts.purge_sessions()
    if purged:
        log.info("Forgot %d sessions unused for 30 days.", purged)

    bridge = BridgeClient(settings.bridge_host, settings.bridge_port,
                          settings.secret_file, accounts)
    app = create_app(accounts, bridge, intros=Intros(settings.intros).load(),
                     background=(bridge.run,))

    if os.environ.get("TABLESCREEN_GATEWAY_IN_CONTAINER"):
        # Its own addresses mean nothing outside; the PC's port is compose's.
        port = os.environ.get("TABLESCREEN_GATEWAY_PUBLIC_PORT", str(settings.port))
        log.info("The webapp: https://<this PC's LAN address>:%s (in a container;"
                 " the bridge is %s:%s).", port, settings.bridge_host, settings.bridge_port)
        http_port = os.environ.get("TABLESCREEN_GATEWAY_PUBLIC_HTTP_PORT",
                                   str(settings.http_port))
        http_links = f"http://<this PC's LAN address>:{http_port}"
    else:
        links = [f"https://{a}:{settings.port}" for a in lan_addresses()]
        log.info("The webapp: %s", ", ".join(links) or f"https://localhost:{settings.port}")
        http_links = ", ".join(f"http://{a}:{settings.http_port}" for a in lan_addresses()) \
            or f"http://localhost:{settings.http_port}"
    if settings.http_port:
        log.warning("ALSO PLAIN HTTP, UNENCRYPTED: %s. Passwords and sessions sent this way"
                    " can be read on the network; only for a device that can't accept the"
                    " certificate, and only for this session.", http_links)

    common = dict(host=settings.host, log_level="warning", access_log=False,
                  ws_max_size=64 * 1024)    # pages send nothing big; pings find dead ones
    servers = [uvicorn.Server(uvicorn.Config(
        app, port=settings.port, ssl_certfile=str(settings.cert_file),
        ssl_keyfile=str(settings.key_file), **common))]
    if settings.http_port:
        # Same app; the bridge client and hub run once, in the HTTPS server's lifespan.
        servers.append(uvicorn.Server(uvicorn.Config(
            app, port=settings.http_port, lifespan="off", **common)))
    try:
        failed = asyncio.run(serve(servers))
    except KeyboardInterrupt:
        failed = 0
    if failed:
        sys.exit(failed)


async def serve(servers: list[uvicorn.Server]) -> int:
    """Run the servers until one stops (Ctrl-C, or a port in use), then stop
    the others. The exit code: 0, or uvicorn's when one couldn't start."""
    async def run(server: uvicorn.Server) -> int:
        try:
            await server.serve()
        except SystemExit as exc:       # uvicorn's way out after logging why
            return exc.code if isinstance(exc.code, int) else 1
        return 0

    tasks = [asyncio.create_task(run(server)) for server in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for server in servers:
        server.should_exit = True
    return max(await asyncio.gather(*tasks))


if __name__ == "__main__":
    main()
