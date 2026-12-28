"""The only way out of this program. Isolated from the internet, it talks to the user's own network and nothing else."""

import contextlib
import http.client
import ipaddress
import socket
import urllib.request
from urllib.parse import urlsplit

from . import stopping
from .config import load_config
from .text import Text

# Addresses of private networks like Tailscale, which Python does not count as private
SHARED_ADDRESSES = ipaddress.ip_network("100.64.0.0/10")


class Isolated(OSError):
    """The program is isolated from the internet, and this needs the internet."""


class CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """A server at home must not send us out of the house."""

    def redirect_request(self, request, file, code, message, headers, new_url):
        check_own_network(new_url)
        return super().redirect_request(request, file, code, message, headers, new_url)


class StoppableConnection(http.client.HTTPConnection):
    """A model may think for minutes before the first word. Cutting the line is the only way to stop it."""

    def connect(self) -> None:
        super().connect()
        line = self.sock

        def cut() -> None:
            # The request may have ended long ago
            with contextlib.suppress(OSError):
                line.shutdown(socket.SHUT_RDWR)

        stopping.on_stop(cut)


class StoppableHTTP(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(StoppableConnection, request)


def is_isolated() -> bool:
    return load_config().network.isolated


def check_internet() -> None:
    if is_isolated():
        raise Isolated(Text("The program is isolated from the internet"))


def open_url(request: urllib.request.Request, timeout: float):
    """Every request of this program goes through here."""
    if not is_isolated():
        return urllib.request.build_opener(StoppableHTTP()).open(request, timeout=timeout)
    check_own_network(request.full_url)
    # A proxy could stand outside, so it is not used.
    opener = urllib.request.build_opener(StoppableHTTP(), urllib.request.ProxyHandler({}), CheckedRedirects)
    return opener.open(request, timeout=timeout)


def check_own_network(url: str) -> None:
    host = urlsplit(url).hostname or ""
    for entry in socket.getaddrinfo(host, None):
        address = ipaddress.ip_address(entry[4][0].split("%")[0])
        if not is_own_address(address):
            raise Isolated(Text("The program is isolated from the internet, and {host} is outside", host=host))


def is_own_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return address.is_private or address.is_loopback or address.is_link_local or address in SHARED_ADDRESSES
