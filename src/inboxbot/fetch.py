import asyncio
import hashlib
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
USER_AGENT = 'Mozilla/5.0 (compatible; InboxBot/1.0)'
TRACKING_PARAM = re.compile(r'^(utm_\w+|fbclid|gclid|yclid|mc_eid|mc_cid|igshid|ref|ref_src)$')
URL_RE = re.compile(r'https?://[^\s<>"\']+')


class UnsafeURL(Exception):
    pass


@dataclass
class Preview:
    title: str = ''
    description: str = ''
    image_url: str | None = None
    content: str = ''
    domain: str = ''


def extract_urls(text: str) -> list[str]:
    return [m.group(0).rstrip('.,;:!?)]') for m in URL_RE.finditer(text or '')]


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = (parts.hostname or '').lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f'{host}:{port}' if port and port not in (80, 443) else host
    path = parts.path or '/'
    if len(path) > 1:
        path = path.rstrip('/')
    query = urlencode(
        sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING_PARAM.match(k))
    )
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ''))


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode()).hexdigest()


def domain_of(url: str) -> str:
    return (urlsplit(url).hostname or '').removeprefix('www.')


def reading_minutes(text: str) -> int:
    return max(1, round(len(text.split()) / 220))


async def _ensure_public(host: str) -> None:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURL('адрес не резолвится') from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if getattr(ip, 'ipv4_mapped', None):
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UnsafeURL('внутренний адрес')


async def _fetch(url: str) -> tuple[str, bytes]:
    async with httpx.AsyncClient(
        timeout=10, follow_redirects=False, headers={'User-Agent': USER_AGENT}
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ('http', 'https') or not parts.hostname:
                raise UnsafeURL('только http(s)')
            await _ensure_public(parts.hostname)
            async with client.stream('GET', url, headers={'Accept': 'text/html,*/*;q=0.5'}) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers.get('location', ''))
                    continue
                resp.raise_for_status()
                ctype = resp.headers.get('content-type', '')
                if 'html' not in ctype and 'text' not in ctype:
                    return url, b''
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        break
                return url, bytes(body)
    raise UnsafeURL('слишком много редиректов')


def parse_html(base_url: str, body: bytes) -> Preview:
    soup = BeautifulSoup(body, 'lxml')

    def meta(*keys: str) -> str:
        for key in keys:
            tag = soup.find('meta', attrs={'property': key}) or soup.find('meta', attrs={'name': key})
            if tag and tag.get('content'):
                return ' '.join(str(tag['content']).split())
        return ''

    title = meta('og:title', 'twitter:title')
    if not title and soup.title and soup.title.string:
        title = ' '.join(soup.title.string.split())
    image = meta('og:image', 'twitter:image')

    for tag in soup(['script', 'style', 'noscript', 'svg', 'nav', 'header', 'footer', 'aside', 'form', 'iframe']):
        tag.decompose()
    root = soup.find('article') or soup.find('main') or soup.body or soup
    lines = (' '.join(line.split()) for line in root.get_text('\n').splitlines())
    content = '\n'.join(line for line in lines if line)[:60_000]

    return Preview(
        title=title[:300],
        description=meta('og:description', 'description', 'twitter:description'),
        image_url=urljoin(base_url, image) if image else None,
        content=content,
    )


async def fetch_preview(url: str) -> Preview:
    final, body = await _fetch(url)
    preview = parse_html(final, body) if body else Preview()
    preview.domain = domain_of(final)
    return preview
