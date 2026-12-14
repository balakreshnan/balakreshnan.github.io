"""Refresh the static portfolio from public feeds. Run with Python 3.10+."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html import escape
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

PAGE = Path(__file__).resolve().parents[1] / "index.html"
SITE = "https://balakreshnan.github.io/"
SOURCES = {
    "medium": ("Medium", "https://balabala76.medium.com/feed"),
    "substack": ("Substack", "https://balamuruganbalakreshnan.substack.com/feed"),
    "github": ("GitHub", "https://api.github.com/users/balakreshnan/repos?sort=pushed&per_page=30"),
    "models": ("Hugging Face", "https://huggingface.co/api/models?author=Balab2021&sort=lastModified&limit=3"),
    "datasets": ("Datasets", "https://huggingface.co/api/datasets?author=Balab2021&sort=lastModified&limit=3"),
    "youtube": ("YouTube", "https://www.youtube.com/feeds/videos.xml?channel_id=UC7gCcd9YoLx2CKfnTi1gacg"),
    "podcast": ("Think Tank AI", "https://www.youtube.com/feeds/videos.xml?channel_id=UCYWOJzXiIsbHkebxhHS9T4A"),
}


def entries(key, raw):
    if key in ("models", "datasets"):
        path = "datasets/" if key == "datasets" else ""
        for item in json.loads(raw):
            owner, name = item["id"].split("/")
            if owner == "Balab2021" and re.fullmatch(r"[\w.-]+", name):
                yield item["lastModified"], name.replace("-", " "), f"https://huggingface.co/{path}{item['id']}"
    elif key == "github":
        for repo in json.loads(raw):
            if (repo["fork"] or repo["archived"] or repo["private"] or
                    repo["name"] == "balakreshnan.github.io" or repo["owner"]["login"] != "balakreshnan"):
                continue
            yield repo["pushed_at"], repo["name"], repo["html_url"]
    else:
        root = ET.fromstring(raw)
        for entry in root.findall("{*}entry"):
            video = entry.findtext("{*}videoId", "")
            if re.fullmatch(r"[\w-]{11}", video):
                yield entry.findtext("{*}published"), entry.findtext("{*}title"), "https://www.youtube.com/watch?v=" + video
        for post in root.findall("channel/item"):
            date = parsedate_to_datetime(post.findtext("pubDate")).astimezone(timezone.utc)
            link = urlsplit(post.findtext("link"))
            yield date.isoformat(), post.findtext("title"), urlunsplit(link._replace(query="", fragment=""))


def render(key):
    label, url = SOURCES[key]
    req = Request(url, headers={"User-Agent": "BalaPortfolio/1.0 (+https://balakreshnan.github.io/)"})
    with urlopen(req, timeout=15) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000 or b"<!ENTITY" in raw:
        raise ValueError("Unexpected feed format or size")
    rows = []
    for stamp, title, href in entries(key, raw):
        link = urlsplit(href)
        if link.scheme != "https" or link.netloc not in {
            "www.youtube.com", "github.com", "huggingface.co", "balamuruganbalakreshnan.substack.com",
            "balabala76.medium.com", "medium.com", "www.medium.com",
        }:
            continue
        day = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)
        title = " ".join(title.split())
        if not title:
            continue
        rows.append(f'          <li><a href="{escape(href)}" target="_blank" rel="noopener">'
                    f'<time datetime="{day:%Y-%m-%d}">{day:%b} {day.day}, {day.year}</time>'
                    f'<span>{escape(title)}</span><span aria-hidden="true">↗</span></a></li>')
        if len(rows) == 3:
            break
    if not rows:
        raise ValueError("No valid items")
    print(f"{label}: {len(rows)} items")
    return "\n".join(rows)


def write_rss(page):
    """Build the public feed from the same saved entries, including cached sources."""
    items = []
    for key, (label, _) in SOURCES.items():
        section = page.split(f"<!-- feed:{key} -->")[1].split(f"<!-- /feed:{key} -->")[0]
        for link in ET.fromstring(f"<ul>{section}</ul>").findall("li/a"):
            date = link.find("time").attrib["datetime"]
            items.append((date, label, link.findtext("span"), link.attrib["href"]))
    rss = ET.Element("rss", version="2.0", **{"xmlns:atom": "http://www.w3.org/2005/Atom"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Latest from Bala Balakreshnan"
    ET.SubElement(channel, "link").text = SITE + "#insights"
    ET.SubElement(channel, "description").text = (
        "AI articles, videos, models, datasets and public software updates by Balamurugan Balakreshnan."
    )
    ET.SubElement(channel, "atom:link", href=SITE + "feed.xml", rel="self", type="application/rss+xml")
    for day, source, title, url in sorted(items, key=lambda item: item[0], reverse=True):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = f"{source} · {title}"
        ET.SubElement(item, "category").text = source
        ET.SubElement(item, "link").text = url
        ET.SubElement(item, "guid", isPermaLink="false").text = f"{url}#{day}"
        date = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
        ET.SubElement(item, "pubDate").text = format_datetime(date, usegmt=True)
    ET.indent(rss)
    xml = ET.tostring(rss, encoding="unicode", xml_declaration=True) + "\n"
    feed = PAGE.with_name("feed.xml")
    if not feed.exists() or feed.read_text(encoding="utf-8") != xml:
        feed.write_text(xml, encoding="utf-8", newline="\n")


def main():
    original = PAGE.read_text(encoding="utf-8")
    page = original
    failures = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        requests = {key: pool.submit(render, key) for key in SOURCES}
        for key, task in requests.items():
            start, end = f"<!-- feed:{key} -->", f"<!-- /feed:{key} -->"
            if page.count(start) != 1 or page.count(end) != 1:
                raise ValueError(f"Missing or duplicate markers for {key}")
            before, remainder = page.split(start)
            previous, after = remainder.split(end)
            try:
                rows = task.result()
            except Exception as error:
                print(f"Keeping previous {key} items: {error}")
                failures.append(key)
                continue
            page = before + start + "\n" + rows + "\n        " + end + after
    if len(failures) == len(SOURCES):
        raise SystemExit("All feeds failed, leaving the page untouched")
    write_rss(page)
    if page != original:
        PAGE.write_text(page, encoding="utf-8", newline="\n")
    if failures:
        print(f"::warning::Unavailable feeds: {', '.join(failures)}")


if __name__ == "__main__":
    main()
