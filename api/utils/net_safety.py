import ipaddress
import socket
from urllib.parse import urlparse

# Link-local / metadata / loopback networks that must never be contacted by
# the platform backend on behalf of a tenant or an admin.
_LOOPBACK_IPV4 = ipaddress.ip_network("127.0.0.0/8")
_LOOPBACK_IPV6 = ipaddress.ip_network("::1/128")
_LINK_LOCAL = ipaddress.ip_network("169.254.0.0/16")
_ZERO_IPV4 = ipaddress.ip_network("0.0.0.0/8")
_LINK_LOCAL_V6 = ipaddress.ip_network("fe80::/10")

_IS_PRIVATE_IPV4 = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_ULA_IPV6 = ipaddress.ip_network("fc00::/7")


def _host_is_loopback(host: str) -> bool:
    return host.lower() in ("localhost", "localhost.localdomain", "ip6-localhost")


def _ip_is_sensitive(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 4:
        return (
            addr in _LOOPBACK_IPV4
            or addr in _LINK_LOCAL
            or addr in _ZERO_IPV4
        )
    return addr in _LOOPBACK_IPV6 or addr in _LINK_LOCAL_V6


def _ip_is_metadata(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) == ipaddress.ip_address("169.254.169.254")
    except ValueError:
        return False


def _ip_is_loopback(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 4:
        return addr in _LOOPBACK_IPV4
    return addr in _LOOPBACK_IPV6


def _ip_is_private_ok(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version == 4:
        return any(addr in net for net in _IS_PRIVATE_IPV4)
    return addr in _ULA_IPV6


def validate_db_host(host: str) -> str | None:
    """Reject hosts the platform must never connect to on a tenant's behalf.

    Loopback hosts (localhost / 127.0.0.1) are allowed because admins
    legitimately connect on-premise databases running on the same machine.
    Link-local, the 0.0.0.0 block and the cloud-metadata address are still
    rejected. RFC1918 / ULA private ranges are allowed because on-premise
    databases are a legitimate deployment.
    """
    host = (host or "").strip().lower()
    if not host:
        return "Host must not be empty."
    if _host_is_loopback(host):
        return None
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return f"Could not resolve host '{host}'."
    for info in infos:
        ip = info[4][0]
        if _ip_is_metadata(ip):
            return "Cloud-metadata addresses are not allowed."
        if _ip_is_loopback(ip):
            return None
        if _ip_is_sensitive(ip):
            return "Link-local / reserved addresses are not allowed."
    return None


def validate_local_llm_url(url: str) -> str | None:
    """Validate the admin-configured local-LLM `base_url`.

    The local-LLM feature is by design server-local, so loopback and RFC1918
    LAN hosts are allowed, but the URL must never target a public host (which
    would let a stored API key be shipped to an arbitrary server) or a
    link-local / cloud-metadata address.
    """
    url = (url or "").strip()
    if not url:
        return "base_url must not be empty."
    if not url.startswith("http://") and not url.startswith("https://"):
        return "base_url must start with http:// or https://."
    parsed = urlparse(url)
    host = parsed.hostname or ""
    host = host.strip().strip("[]").lower()
    if not host:
        return "base_url must contain a host."
    if _host_is_loopback(host):
        return None
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return f"Could not resolve host '{host}'."
    for info in infos:
        ip = info[4][0]
        if _ip_is_metadata(ip):
            return "Cloud-metadata addresses are not allowed."
        if _ip_is_loopback(ip):
            return None
        if _ip_is_sensitive(ip):
            return "Link-local / reserved addresses are not allowed for a local LLM."
        if not _ip_is_private_ok(ip):
            return "Local-LLM base_url must point at a loopback or private-network host, not a public host."
    return None
