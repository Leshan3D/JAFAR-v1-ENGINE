"""Public search and official-source excerpts for the local analyst."""
import os
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup

AGENCIES = ("federalreserve.gov", "whitehouse.gov", "treasury.gov", "eia.gov",
            "bls.gov", "bea.gov", "ecb.europa.eu", "bankofengland.co.uk",
            "bis.org", "opec.org", "iea.org")


def public_link(url):
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username and not parts.password


def search(query):
    if not 2 <= len(query) <= 320:
        raise ValueError("Provide a short public search query.")
    headers = {"User-Agent": "Mozilla/5.0"}
    if key := os.getenv("BRAVE_SEARCH_API_KEY"):
        result = requests.get("https://api.search.brave.com/res/v1/web/search",
                              params={"q": query, "count": 5}, headers={"X-Subscription-Token": key},
                              timeout=12)
        result.raise_for_status()
        return [{"title": r["title"], "url": r["url"], "kind": "search excerpt",
                 "text": BeautifulSoup(r.get("description", ""), "html.parser").get_text(" ")[:900]}
                for r in result.json().get("web", {}).get("results", [])[:5] if public_link(r["url"])]

    try:
        result = requests.get("https://html.duckduckgo.com/html/", params={"q": query},
                              headers=headers, timeout=8)
        result.raise_for_status()
        rows = []
        for item in BeautifulSoup(result.content, "html.parser").select(".result"):
            link, snippet = item.select_one(".result__a"), item.select_one(".result__snippet")
            if not link:
                continue
            url = urljoin(result.url, link.get("href", ""))
            if urlsplit(url).hostname in ("duckduckgo.com", "html.duckduckgo.com"):
                url = parse_qs(urlsplit(url).query).get("uddg", [""])[0]
            if public_link(url):
                rows.append({"title": link.get_text(" ", strip=True), "url": url, "kind": "search excerpt",
                             "text": snippet.get_text(" ", strip=True)[:900] if snippet else ""})
        if rows:
            return rows[:5]
    except requests.RequestException:
        pass
    result = requests.get("https://news.google.com/rss/search", headers=headers,
                          params={"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"}, timeout=10)
    result.raise_for_status()
    items = ElementTree.fromstring(result.content).findall("./channel/item")
    return [{"title": item.findtext("title"), "url": item.findtext("link"), "kind": "headline only",
             "publisher": item.findtext("source"), "published": item.findtext("pubDate")}
            for item in items[:5] if public_link(item.findtext("link", ""))]


def official_page(url):
    # Fixed public hosts only, including on redirects. Never fetch a model-supplied arbitrary address.
    for _ in range(4):
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.")
        if host not in AGENCIES or parts.scheme != "https" or parts.netloc not in (host, "www."+host):
            raise ValueError("READ accepts HTTPS pages on the supported official domains only.")
        with requests.get(url, timeout=10, stream=True, allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            if "html" not in response.headers.get("Content-Type", "").lower():
                raise ValueError("This source has no readable HTML edition.")
            body = bytearray()
            for block in response.iter_content(16384):
                body.extend(block)
                if len(body) > 1_000_000:
                    raise ValueError("Official source exceeds the page limit.")
        page = BeautifulSoup(bytes(body), "html.parser")
        article = page.select_one("article") or page.select_one("#article") or page.select_one("main") or page
        text = "\n".join(p.get_text(" ", strip=True) for p in article.select("h1,h2,h3,time,p") if p.get_text(strip=True))
        if not text.strip():
            raise ValueError("The official page has no extractable statement.")
        return [{"title": page.title.get_text(" ", strip=True) if page.title else host,
                 "url": url, "kind": "official page excerpt", "text": text[:12000]}]
    raise ValueError("Official source redirected too many times.")
