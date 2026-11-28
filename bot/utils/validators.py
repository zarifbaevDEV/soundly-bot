"""Utility functions for URL validation and sanitization."""

import re
from typing import Optional
from urllib.parse import urlparse


# Instagram URL patterns
INSTAGRAM_PATTERNS = [
    # Share links (new Instagram mobile app format: /share/..., /share/reel/..., /share/p/...)
    re.compile(r"https?://(?:www\.|m\.)?instagram\.com/share/(?:reel/|p/)?([A-Za-z0-9_-]+)/?"),
    # Reels (including /username/reel/...)
    re.compile(r"https?://(?:www\.|m\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?reels?/([A-Za-z0-9_-]+)/?"),
    # Posts (including /username/p/...)
    re.compile(r"https?://(?:www\.|m\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?p/([A-Za-z0-9_-]+)/?"),
    # Stories
    re.compile(r"https?://(?:www\.|m\.)?instagram\.com/stories/([A-Za-z0-9_.]+)/(\d+)/?"),
    # TV / IGTV
    re.compile(r"https?://(?:www\.|m\.)?instagram\.com/tv/([A-Za-z0-9_-]+)/?"),
    # Short URL
    re.compile(r"https?://instagr\.am/(?:p|reels?)/([A-Za-z0-9_-]+)/?"),
]

# Dangerous URL patterns to block (SSRF prevention)
BLOCKED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "10.",
    "172.16.",
    "172.17.",
    "172.18.",
    "172.19.",
    "172.20.",
    "172.21.",
    "172.22.",
    "172.23.",
    "172.24.",
    "172.25.",
    "172.26.",
    "172.27.",
    "172.28.",
    "172.29.",
    "172.30.",
    "172.31.",
    "192.168.",
    "169.254.",
    "metadata.google",
]


def is_valid_instagram_url(url: str) -> bool:
    """Check if the given URL is a valid Instagram URL."""
    if not url or not isinstance(url, str):
        return False

    url = url.strip()

    # Check for SSRF / malicious URLs
    if _is_blocked_url(url):
        return False

    for pattern in INSTAGRAM_PATTERNS:
        if pattern.match(url):
            return True

    return False


def extract_instagram_url(text: str) -> Optional[str]:
    """Extract the first Instagram URL from a text message."""
    if not text:
        return None

    # Try to find Instagram URL in the text
    url_pattern = re.compile(
        r"https?://(?:www\.|m\.)?(?:instagram\.com|instagr\.am)/\S+"
    )
    match = url_pattern.search(text)
    if match:
        url = match.group(0).rstrip(".,;:!?)")
        if is_valid_instagram_url(url):
            return url

    return None


def get_instagram_content_type(url: str) -> Optional[str]:
    """Determine the type of Instagram content from the URL."""
    if not url:
        return None

    url = url.strip()

    if re.search(r"/reels?/", url):
        return "reel"
    elif re.search(r"/stories/", url):
        return "story"
    elif re.search(r"/tv/", url):
        return "tv"
    elif re.search(r"/p/", url):
        return "post"

    return None


def _is_blocked_url(url: str) -> bool:
    """Check if a URL targets a blocked/internal host."""
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        for blocked in BLOCKED_HOSTS:
            if hostname.startswith(blocked) or hostname == blocked:
                return True
        return False
    except Exception:
        return True


def sanitize_filename(filename: str) -> str:
    """Remove unsafe characters from a filename."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", filename)
