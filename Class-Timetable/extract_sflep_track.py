#!/usr/bin/env python3
"""Extract paragraph text from an SFLEP Track page."""

from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


# 这两个值可以直接手动修改：
CHAPTER = "2"       # URL 中的 /2/
TRACK = "2-4-A"     # URL 中的 Track 2-4-B

COURSE_PATH = "New College English Viewing Listening Speaking 4"
BASE_URL = "https://centercourseware.sflep.com/"


def build_url(chapter: str = CHAPTER, track: str = TRACK) -> str:
    """Build an SFLEP Track URL from the two user-editable path parts."""
    # quote() 负责空格等字符的 URL 编码；连字符保留不变。
    course = quote(COURSE_PATH, safe="")
    chapter_part = quote(str(chapter).strip("/"), safe="")
    track_part = quote(str(track).strip("/"), safe="-")
    return f"{BASE_URL}{course}/data/{chapter_part}/Track%20{track_part}.html"


def fetch_html(url: str, timeout: float = 20.0) -> tuple[str, str]:
    request = Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; Genshin-Impact/7.0)"},
    )
    with urlopen(request, timeout=timeout) as response:
        content = response.read()
        final_url = response.geturl()
        content_type = response.headers.get("Content-Type", "")

    # 该站点通常不声明 charset，但正文实际是 UTF-8。
    match = re.search(r"charset=([\w.-]+)", content_type, flags=re.I)
    encoding = match.group(1) if match else "utf-8"
    return content.decode(encoding, errors="replace"), final_url


class ParagraphParser(HTMLParser):
    """Collect visible text inside top-level paragraph elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self.in_paragraph = False
        self.buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "p" and not self.in_paragraph:
            self.in_paragraph = True
            self.buffer = []

    def handle_data(self, data: str) -> None:
        if self.in_paragraph:
            self.buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "p" and self.in_paragraph:
            text = re.sub(r"\s+", " ", "".join(self.buffer)).strip()
            if text:
                self.paragraphs.append(text)
            self.in_paragraph = False
            self.buffer = []


def parse_track(html: str, url: str) -> dict[str, Any]:
    parser = ParagraphParser()
    parser.feed(html)
    parser.close()

    return {
        "url": url,
        "paragraph_count": len(parser.paragraphs),
        "paragraphs": parser.paragraphs,
        "text": "\n\n".join(parser.paragraphs),
    }


def render_markdown(data: dict[str, Any]) -> str:
    lines = [f"# SFLEP Track 文本", "", f"来源：{data['url']}", ""]
    for index, paragraph in enumerate(data["paragraphs"], start=1):
        lines.extend([f"## 段落 {index}", "", paragraph, ""])
    return "\n".join(lines)


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--chapter", default=CHAPTER, help="URL 中的目录编号，例如 2")
    cli.add_argument("--track", default=TRACK, help="Track 编号，例如 2-4-B")
    cli.add_argument("-o", "--output", type=Path, help="输出文件路径")
    cli.add_argument("--format", choices=("json", "markdown"), default="json")
    args = cli.parse_args()

    url = build_url(args.chapter, args.track)
    try:
        html, final_url = fetch_html(url)
        data = parse_track(html, final_url)
    except (HTTPError, URLError, UnicodeError) as exc:
        print(f"提取失败：{exc}", file=sys.stderr)
        return 1

    output = (
        json.dumps(data, ensure_ascii=False, indent=2)
        if args.format == "json"
        else render_markdown(data)
    )
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
        print(f"已写入 {args.output}（共 {data['paragraph_count']} 段）")
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
