"""Internet connectivity and web search for NICO Boosted.

Works with both Groq and Ollama backends.
"""

import json
from urllib.parse import quote_plus

from safety import ToolError

import actions


def search_in_browser(query, site="google"):
    """Open a Google or YouTube search in the browser."""
    query = str(query).strip()
    if not query:
        raise ToolError("What should I search for?")

    if str(site).lower() == "youtube":
        url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
    else:
        url = "https://www.google.com/search?q=" + quote_plus(query)

    actions._open_url(url)
    actions.log(f"search {url}")
    return f"Opened a {site} search for '{query}'."


def search_images(query, max_results=4):
    """Search for images and return preview URLs."""
    try:
        from ddgs import DDGS

        results = DDGS(timeout=8).images(
            query,
            max_results=max_results,
            safesearch="strict",
        )

        cleaned = []
        for result in results or []:
            if not isinstance(result, dict):
                continue

            image_url = result.get("image")
            page_url = result.get("url") or result.get("page")

            if not isinstance(image_url, str) or not isinstance(page_url, str):
                continue

            cleaned.append({
                "title": str(result.get("title") or "Image result"),
                "image_url": image_url,
                "url": page_url,
                "source": str(result.get("source") or ""),
            })

        return cleaned[:max_results]
    except Exception:
        return []


def download_preview(url):
    """Download a size-limited HTTP(S) image preview."""
    try:
        from urllib.parse import urlparse

        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None

        import requests

        with requests.get(
            url,
            timeout=(3, 8),
            stream=True,
            headers={"User-Agent": "NICO-Desktop/1.0"},
        ) as response:
            response.raise_for_status()

            content_type = response.headers.get(
                "Content-Type", ""
            ).lower()

            if not content_type.startswith(
                ("image/jpeg", "image/png", "image/webp", "image/gif")
            ):
                return None

            received = bytearray()

            for chunk in response.iter_content(chunk_size=16_384):
                if not chunk:
                    continue

                received.extend(chunk)
                if len(received) > 2_000_000:  # 2MB limit
                    return None

            return bytes(received) if received else None

    except requests.RequestException:
        return None
    except Exception:
        return None


def should_search_images(message):
    if not isinstance(message, str):
        return False

    text = message.lower().strip()
    return any(
        phrase in text
        for phrase in (
            "show me",
            "find image",
            "find images",
            "find photo",
            "find photos",
            "picture",
            "pictures",
            "image",
            "images",
            "wallpaper",
        )
    )