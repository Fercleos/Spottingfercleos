#!/usr/bin/env python3
"""Refresh the JetPhotos registration list from Fercleos' public gallery."""
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://www.jetphotos.com"
SEARCH = BASE + "/search"
PARAMS = {
    "photographer-group": "photographer%3B231561",
    "sort-order": "0",
}
OUT = Path("data/jetphotos.json")
MAX_PAGES = 60
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SpottingfercleosGallerySync/1.0; public profile sync)"
}
PHOTO_RE = re.compile(r"/photo/(\d+)")
REG_RE = re.compile(r"^[A-Z0-9][A-Z0-9 .-]{0,15}$", re.I)


def card_text(anchor):
    node = anchor
    # The gallery card exposes the photographer and registration in its
    # immediate card wrapper. Walk a few levels to tolerate layout changes.
    for _ in range(4):
        if node.parent is None:
            break
        node = node.parent
        text = node.get_text("\n", strip=True)
        if "Fercleos" in text and len(text) < 700:
            lines = [x.strip() for x in text.splitlines() if x.strip()]
            for i, line in enumerate(lines):
                if line.casefold() == "fercleos" and i + 1 < len(lines):
                    candidate = lines[i + 1]
                    if REG_RE.fullmatch(candidate):
                        return candidate
    return None


def main():
    session = requests.Session()
    session.headers.update(HEADERS)
    photos = []
    seen_urls = set()
    seen_regs = set()
    page_count = 0

    for page in range(1, MAX_PAGES + 1):
        params = dict(PARAMS, page=page)
        response = session.get(SEARCH, params=params, timeout=30)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        anchors = [a for a in soup.select('a[href*="/photo/"]') if PHOTO_RE.search(a.get("href", ""))]
        if not anchors:
            if page == 1 or "Photo results" not in response.text:
                raise RuntimeError("JetPhotos did not return the expected public gallery; keeping previous data.")
            break

        page_count = page
        new_on_page = 0
        for anchor in anchors:
            href = urljoin(BASE, anchor["href"])
            match = PHOTO_RE.search(href)
            if not match or href in seen_urls:
                continue
            seen_urls.add(href)
            registration = card_text(anchor)
            if not registration:
                continue
            registration = re.sub(r"\s+", "", registration).upper()
            photos.append({"registration": registration, "url": href, "photo_id": match.group(1)})
            new_on_page += 1
        # The site displays 30 results per page. Stop only when it signals
        # the end or returns no new photo URLs.
        if page > 1 and new_on_page == 0:
            break
        time.sleep(1.2)

    if not photos:
        raise RuntimeError("No photographer-owned photo records were extracted; keeping previous data.")

    # Search results are newest accepted first, so first occurrence wins.
    latest = {}
    for item in photos:
        latest.setdefault(item["registration"], item)

    payload = {
        "photographer_id": 231561,
        "photographer": "Fercleos",
        "source": "https://www.jetphotos.com/photographer/231561/photos",
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pages_scanned": page_count,
        "photos_found": len(photos),
        "unique_registrations": len(latest),
        "registrations": list(latest.values()),
    }
    # Guard against partial pages, CAPTCHA responses, or a changed page layout.
    if len(photos) < 500 or len(latest) < 450:
        raise RuntimeError(f"Incomplete gallery ({len(photos)} photos / {len(latest)} registrations); keeping previous app data.")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")

    # Refresh the registration Set and latest individual-photo URL map in the app.
    index_path = Path("index.html")
    html = index_path.read_text(encoding="utf-8")
    start = html.find("  const jetPhotosRegistrations=new Set([")
    marker = "  ].map(normalizeRegistration));"
    end = html.find(marker, start)
    if start < 0 or end < 0:
        raise RuntimeError("Could not locate JetPhotos registration block in index.html")
    end += len(marker)
    regs = sorted(latest.keys())
    set_block = "  const jetPhotosRegistrations=new Set([\\n" + ",\\n".join(
        "   " + json.dumps(reg, ensure_ascii=False) for reg in regs
    ) + "\\n  ].map(normalizeRegistration));"
    url_map = "  const jetPhotosLatestUrls=new Map([\\n" + ",\\n".join(
        "   [" + json.dumps(re.sub(r"[^A-Z0-9]", "", reg.upper())) + ", " + json.dumps(item["url"]) + "]"
        for reg, item in sorted(latest.items())
    ) + "\\n  ]);"
    html = html[:start] + set_block + "\\n" + url_map + html[end:]
    old_url = 'const jetPhotoUrl=registrationKey==="DAIDE"?"https://www.jetphotos.com/photo/11657375":"https://www.jetphotos.com/photographer/231561/photos";'
    new_url = 'const jetPhotoUrl=jetPhotosLatestUrls.get(registrationKey)||"https://www.jetphotos.com/photographer/231561/photos";'
    if old_url not in html:
        raise RuntimeError("Could not locate current JetPhotos badge URL expression")
    html = html.replace(old_url, new_url)
    index_path.write_text(html, encoding="utf-8")
    print(f"JetPhotos sync: {len(photos)} photos, {len(latest)} registrations, {page_count} pages.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"JetPhotos sync failed safely: {exc}", file=sys.stderr)
        sys.exit(1)
