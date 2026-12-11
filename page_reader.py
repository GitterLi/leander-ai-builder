import json
import socket
from http.client import HTTPConnection, HTTPSConnection, HTTPException as HTTPClientError
from ipaddress import ip_address, ip_network
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from providers import tls_context

MAX_HTML_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 16_000
MAX_REDIRECTS = 4
TIMEOUT = 12
SYNTHETIC_DNS_RANGE = ip_network("198.18.0.0/15")


class PageReadError(ValueError):
    pass


def resolve_public_dns(host: str, port: int) -> list:
    # A local network proxy can return synthetic IPs. Resolve the name again
    # over HTTPS and connect only to the independently verified public IPs.
    for record_type in (1, 28):
        connection = HTTPSConnection("dns.google", timeout=TIMEOUT, context=tls_context)
        try:
            query = urlencode({"name": host, "type": record_type})
            connection.request("GET", "/resolve?" + query, headers={"Accept": "application/dns-json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise PageReadError("Public DNS lookup failed.")
                data = json.loads(response.read(65_537))
        finally:
            connection.close()
        addresses = [
            info
            for answer in data.get("Answer", [])
            if answer["type"] == record_type
            for info in socket.getaddrinfo(
                answer["data"], port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
            )
        ]
        if addresses:
            return addresses
    raise PageReadError("No public DNS address was found for the page.")


def public_connection(host: str, port: int, use_tls: bool) -> HTTPConnection:
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if (
        addresses
        and "." in host.rstrip(".")
        and not host.rstrip(".").replace(".", "").isdigit()
        and all(ip_address(address[0]) in SYNTHETIC_DNS_RANGE for _, _, _, _, address in addresses)
    ):
        addresses = resolve_public_dns(host, port)
    for _, _, _, _, address in addresses:
        ip = ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise PageReadError("read_page only accepts public internet addresses.")

    connection = HTTPConnection(host, timeout=TIMEOUT)
    for family, socktype, protocol, _, address in addresses:
        sock = socket.socket(family, socktype, protocol)
        try:
            sock.settimeout(TIMEOUT)
            sock.connect(address)
            connection.sock = tls_context.wrap_socket(sock, server_hostname=host) if use_tls else sock
            return connection
        except OSError:
            sock.close()
    raise PageReadError("Could not connect to the page.")


def page_response(url: str) -> tuple[bytes | None, str | None, str | None]:
    if any(ord(character) < 32 for character in url) or "\\" in url:
        raise PageReadError("Invalid page URL.")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise PageReadError("read_page requires a public HTTP(S) URL without credentials.")
    use_tls = parts.scheme == "https"
    default_port = 443 if use_tls else 80
    if parts.port not in (None, default_port) or "%" in parts.hostname:
        raise PageReadError("Only standard web ports are allowed.")
    host = parts.hostname.encode("idna").decode("ascii")
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path += "?" + quote(parts.query, safe="/?:@!$&'()*+,;=%-._~[]")

    connection = public_connection(host, default_port, use_tls)
    try:
        connection.request("GET", path, headers={
            "Accept": "text/html, application/xhtml+xml",
            "Accept-Encoding": "identity",
            "User-Agent": "LeanderAIBuilderPageReader/1.0",
        })
        with connection.getresponse() as response:
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise PageReadError("The server returned a redirect without a location.")
                return None, None, urljoin(url, location)
            if response.status != 200:
                raise PageReadError(f"The page returned HTTP {response.status}.")
            if response.headers.get_content_type() not in ("text/html", "application/xhtml+xml"):
                raise PageReadError("The URL did not return an HTML page.")
            body = response.read(MAX_HTML_BYTES + 1)
            if len(body) > MAX_HTML_BYTES:
                raise PageReadError("The HTML page exceeds the size limit.")
            return body, response.headers.get_content_charset(), None
    finally:
        connection.close()


def extract_main_text(body: bytes, charset: str | None, url: str) -> tuple[str, str, list[dict[str, str]]]:
    soup = BeautifulSoup(body, "html.parser", from_encoding=charset)
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for element in soup.select("script, style, template, noscript, nav, aside, footer, [hidden], [aria-hidden=true]"):
        element.decompose()
    content = soup.select_one("main, [role=main]") or soup.find("article") or soup.body or soup
    fragment = urlsplit(url).fragment
    if fragment:
        anchor = content.find(id=unquote(fragment))
        if anchor:
            content = anchor if anchor.name == "section" else anchor.find_parent("section") or anchor
    relevant_links = {}
    for anchor in content.find_all("a", href=True):
        label = anchor.get_text(" ", strip=True)
        if not any(phrase in label.casefold() for phrase in (
            "changelog", "change log", "release notes", "what’s new", "what's new"
        )):
            continue
        try:
            href = urljoin(url, anchor["href"])
            scheme = urlsplit(href).scheme
        except ValueError:
            continue
        if scheme in ("http", "https"):
            relevant_links[href] = {"title": label, "url": href}
    return title, content.get_text("\n", strip=True), list(relevant_links.values())[:12]


def read_page(url: str) -> dict:
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        try:
            body, charset, redirect = page_response(current_url)
        except PageReadError:
            raise
        except (OSError, ValueError, HTTPClientError):
            raise PageReadError("Could not fetch the page.") from None
        if redirect is None:
            title, content, links = extract_main_text(body, charset, current_url)
            if not content:
                raise PageReadError("No main text was found on the page.")
            return {
                "url": current_url,
                "title": title or current_url,
                "content": content[:MAX_TEXT_CHARS],
                "truncated": len(content) > MAX_TEXT_CHARS,
                "related_links": links,
            }
        current_url = redirect
    raise PageReadError("The page redirected too many times.")
