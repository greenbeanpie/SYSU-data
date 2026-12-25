#!/usr/bin/env python3
"""Extract questions, choices, and answer keys from an SFLEP exercise page."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


def DEFAULT_URL(CHAPTER="8", SECTION="6-1"): # 章节名
    return (
        "https://centercourseware.sflep.com/"
        "New%20College%20English%20Viewing%20Listening%20Speaking%204/" # 书名
        "data/" + str(CHAPTER) + "/" + str(SECTION) + ".html"
    )


LETTERS = "ABCD"
TOF_LETTERS = "TF"
TOF_LABELS = {"T": "True", "F": "False", "N": "Not mentioned"}
VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
BLANK_TOKEN = "__SFLEP_BLANK_{}__"
SELECT_TOKEN = "__SFLEP_SELECT_{}__"


def fetch_html(url: str, timeout: float = 20.0) -> tuple[str, str]:
    """Download a page and decode it as UTF-8 when the server omits a charset."""
    request = Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; Genshin-Impact/7.0)"},
    )
    with urlopen(request, timeout=timeout) as response:
        content = response.read()
        final_url = response.geturl()
        content_type = response.headers.get("Content-Type", "")

    # The site generally sends text/html without a charset, while the bytes are UTF-8.
    match = re.search(r"charset=([\w.-]+)", content_type, flags=re.I)
    encoding = match.group(1) if match else "utf-8"
    return content.decode(encoding, errors="replace"), final_url


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class ElementNode:
    tag: str
    attrs: dict[str, str | None]
    children: list[ElementNode | str] = field(default_factory=list)
    parent: ElementNode | None = field(default=None, repr=False)


class HtmlTreeParser(HTMLParser):
    """Build a small DOM tree while preserving SFLEP custom elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = ElementNode("root", {})
        self.stack = [self.root]

    def _append_element(
        self, tag: str, attrs: list[tuple[str, str | None]], push: bool
    ) -> None:
        node = ElementNode(tag, dict(attrs), parent=self.stack[-1])
        self.stack[-1].children.append(node)
        if push:
            self.stack.append(node)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._append_element(tag, attrs, tag not in VOID_TAGS)

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self._append_element(tag, attrs, False)

    def handle_endtag(self, tag: str) -> None:
        # Recover gracefully from a malformed closing tag by closing the nearest
        # matching ancestor and anything nested inside it.
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def descendants(node: ElementNode, tag: str | None = None) -> Iterator[ElementNode]:
    for child in node.children:
        if isinstance(child, ElementNode):
            if tag is None or child.tag == tag:
                yield child
            yield from descendants(child, tag)


def first_descendant(node: ElementNode, tag: str) -> ElementNode | None:
    return next(descendants(node, tag), None)


def element_children(node: ElementNode, tag: str | None = None) -> list[ElementNode]:
    return [
        child
        for child in node.children
        if isinstance(child, ElementNode) and (tag is None or child.tag == tag)
    ]


def node_text(node: ElementNode | str) -> str:
    if isinstance(node, str):
        return node
    if node.tag in {"script", "style"}:
        return ""
    if node.tag == "br":
        return "\n"
    return "".join(node_text(child) for child in node.children)


@dataclass
class TokenState:
    blank_index: int = 0
    select_index: int = 0


def text_with_tokens(node: ElementNode | str, state: TokenState) -> str:
    """Render text while replacing blanks/selects with stable local tokens."""
    if isinstance(node, str):
        return node
    if node.tag in {"script", "style"}:
        return ""
    if node.tag == "br":
        return "\n"
    if node.tag == "et-blank":
        token = BLANK_TOKEN.format(state.blank_index)
        state.blank_index += 1
        return token
    if node.tag == "et-select":
        token = SELECT_TOKEN.format(state.select_index)
        state.select_index += 1
        return token
    return "".join(text_with_tokens(child, state) for child in node.children)


def replace_tokens(text: str, blanks: list[str], selections: list[str]) -> str:
    for index, value in enumerate(blanks):
        text = text.replace(BLANK_TOKEN.format(index), value)
    for index, value in enumerate(selections):
        text = text.replace(SELECT_TOKEN.format(index), value)
    return text


@dataclass
class SectionContext:
    name: str
    page_url: str
    subsection: str
    direction: str | None = None
    audio: str | None = None
    video: str | None = None
    subtitles: str | None = None
    fill_options: list[str] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)
    question_number: int = 0

    def next_number(self) -> int:
        self.question_number += 1
        return self.question_number

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"name": self.name, "questions": self.questions}
        if self.direction:
            result["direction"] = self.direction
        return result


class SectionParser:
    """Parse one explicit <tab> or one implicit <et-item> section."""

    def __init__(self, page_url: str, name: str) -> None:
        self.context = SectionContext(name, page_url, name)
        self.question_handlers: dict[str, Callable[[ElementNode], None]] = {
            "et-choice": self._parse_choice,
            "et-tof": self._parse_tof,
            "ol": self._parse_fill_list,
            "table": self._parse_fill_table,
            # The 6/1-2-2 sample uses two summary paragraphs wrapped in
            # <div noinput> rather than an <ol> or <table>.
            "div": self._parse_fill_div,
            # 内联 et-blank（答案即空白内容）的 <p>：词汇配对/看图填标等页
            "p": self._parse_p_fill,
        }
        self.question_matchers: dict[str, Callable[[ElementNode], bool]] = {
            "et-choice": lambda node: True,
            "et-tof": lambda node: True,
            "ol": lambda node: "noinput" in node.attrs
                  or any(descendants(node, "et-blank"))
                  or any(descendants(node, "et-select")),
            # Listening charts on some pages place <et-blank> directly in a
            # normal table and do not mark that table with the site's noinput
            # attribute (for example Chapter 8, section 2-3-3).
            "table": lambda node: "noinput" in node.attrs
            or any(descendants(node, "et-blank"))
            or any(descendants(node, "et-select")),
            "div": lambda node: "noinput" in node.attrs,
            "p": lambda node: (any(descendants(node, "et-blank")) or
                               any(descendants(node, "et-select"))),
        }
        self.metadata_handlers: dict[str, Callable[[ElementNode], None]] = {
            "h3": self._set_subsection,
            "et-audio": self._set_audio,
            "et-video": self._set_video,
            "et-direction": lambda node: None,
            "et-options": lambda node: None,
        }

    def parse(self, section: ElementNode) -> dict[str, Any]:
        direction = first_descendant(section, "et-direction")
        self.context.direction = clean_text(node_text(direction)) if direction else None
        self.context.fill_options = self._find_fill_options(section)
        self._walk(section)
        return self.context.as_dict()

    def _walk(self, node: ElementNode) -> None:
        metadata_handler = self.metadata_handlers.get(node.tag)
        if metadata_handler:
            metadata_handler(node)
            return

        question_handler = self.question_handlers.get(node.tag)
        if question_handler and self.question_matchers[node.tag](node):
            question_handler(node)
            return

        for child in node.children:
            if isinstance(child, ElementNode):
                self._walk(child)

    def _set_subsection(self, node: ElementNode) -> None:
        title = clean_text(node_text(node))
        if title:
            self.context.subsection = title

    def _set_audio(self, node: ElementNode) -> None:
        raw_src = node.attrs.get("src")
        if raw_src:
            self.context.audio = urljoin(self.context.page_url, raw_src)

    def _set_video(self, node: ElementNode) -> None:
        raw_src = node.attrs.get("src")
        if raw_src:
            self.context.video = urljoin(self.context.page_url, raw_src)
        track = first_descendant(node, "track")
        raw_track = track.attrs.get("src") if track else None
        if raw_track:
            self.context.subtitles = urljoin(self.context.page_url, raw_track)

    def _find_fill_options(self, section: ElementNode) -> list[str]:
        options: list[str] = []
        for pool in descendants(section, "et-options"):
            options.extend(
                clean_text(node_text(item))
                for item in descendants(pool, "li")
                if "option" in item.attrs and clean_text(node_text(item))
            )
        return options

    def _append_question(self, question: dict[str, Any]) -> None:
        question["number"] = self.context.next_number()
        question["section"] = self.context.subsection
        if self.context.audio:
            question["audio"] = self.context.audio
        if self.context.video:
            question["video"] = self.context.video
        if self.context.subtitles:
            question["subtitles"] = self.context.subtitles
        self.context.questions.append(question)

    def _choice_options(self, node: ElementNode) -> list[str]:
        list_options = [clean_text(node_text(item)) for item in descendants(node, "li")]
        if list_options:
            return list_options
        span_options = [clean_text(node_text(item)) for item in descendants(node, "span")]
        if span_options:
            return span_options
        return [clean_text(node_text(item)) for item in descendants(node, "option")]

    def _following_sibling_text(self, node: ElementNode) -> str | None:
        parent = node.parent
        if parent is None or parent.tag not in {"p", "li"}:
            return None
        position = next(
            (index for index, child in enumerate(parent.children) if child is node),
            None,
        )
        if position is None:
            return None
        text = clean_text("".join(node_text(child) for child in parent.children[position + 1 :]))
        return text or None

    def _parse_choice(self, node: ElementNode) -> None:
        options = self._choice_options(node)
        key = (node.attrs.get("key") or "").strip().upper()
        stem_node = first_descendant(node, "et-stem")
        stem = clean_text(node_text(stem_node)) if stem_node else None
        stem = stem or self._following_sibling_text(node)

        blanks = [clean_text(node_text(item)) for item in descendants(node, "et-blank")]
        if stem_node and blanks:
            stem_state = TokenState()
            raw_stem = clean_text(text_with_tokens(stem_node, stem_state))
            stem = replace_tokens(raw_stem, blanks, [])

        numeric_keys = [part.strip() for part in key.split(",") if part.strip()]
        if numeric_keys and all(part.isdigit() for part in numeric_keys):
            self._append_indexed_choice(stem, options, numeric_keys, node.attrs)
            return

        # 选项可能多于 4 个（键到 J 等）：按实际长度动态生成字母表
        letters = [k.strip() for k in key.split(",") if k.strip()]
        nlet = len(options)
        for k in letters:
            if k and k.isalpha():
                nlet = max(nlet, ord(k.upper()) - 64)
        L = "".join(chr(65 + i) for i in range(nlet))

        if len(letters) > 1 and all(p in L for p in letters):
            answers = [options[L.index(p)] for p in letters
                       if L.index(p) < len(options)]
            self._append_question({
                "type": "multi_select",
                "question": stem,
                "options": dict(zip(L, options)),
                "answer": answers,
                "answers": answers,
                "answer_text": ", ".join(answers),
            })
            return
        if not key or not options:
            return  # key 缺失/无选项：跳过该题，不阻塞整页解析
        if key not in L:
            raise ValueError(f"Invalid or missing answer key: {key!r}")
        if L.index(key) >= len(options):
            raise ValueError(f"Answer {key!r} is unavailable among {len(options)} options")
        answer = options[L.index(key)]
        question: dict[str, Any] = {
            "question": stem,
            "options": dict(zip(L, options)),
            "answer": key,
            "answer_text": answer,
        }
        if blanks:
            question["type"] = "phrase_choice"
            question["phrases"] = blanks
            question["complete_question"] = clean_text(node_text(stem_node))
        if node.attrs.get("index"):
            question["source_index"] = node.attrs["index"]
        self._append_question(question)

    def _append_indexed_choice(
        self,
        stem: str | None,
        options: list[str],
        numeric_keys: list[str],
        attrs: dict[str, str | None],
    ) -> None:
        indexes = [int(part) for part in numeric_keys]
        if not options or any(index < 1 or index > len(options) for index in indexes):
            raise ValueError(
                f"Answer index out of range: {','.join(numeric_keys)!r} for {len(options)} options"
            )
        answers = [options[index - 1] for index in indexes]
        is_tfn = bool(options) and all(option.upper() in TOF_LABELS for option in options)
        answer_labels = [TOF_LABELS.get(answer.upper(), answer) for answer in answers]
        question: dict[str, Any] = {
            "type": "true_false_not_mentioned" if is_tfn else (
                "multi_select" if len(answers) > 1 else "indexed_choice"
            ),
            "question": stem,
            "options": {str(index): option for index, option in enumerate(options, 1)},
            "answer": answers[0] if len(answers) == 1 else answers,
            "answers": answers,
            "answer_indices": indexes,
            "answer_text": ", ".join(answer_labels),
        }
        if answer_labels != answers:
            question["answer_labels"] = answer_labels
        if "multiple" in attrs:
            question["multiple"] = True
        self._append_question(question)

    def _parse_tof(self, node: ElementNode) -> None:
        key = (node.attrs.get("key") or "").strip().upper()
        statement = clean_text(node_text(node))
        if key not in TOF_LETTERS:
            raise ValueError(f"Invalid or missing true/false key: {key!r}")
        if not statement:
            raise ValueError("True/false question has no statement")
        self._append_question(
            {
                "type": "true_false",
                "question": statement,
                "options": {"T": "True", "F": "False"},
                "answer": key,
                "answer_text": TOF_LABELS[key],
            }
        )

    def _parse_fill_list(self, node: ElementNode) -> None:
        for item in element_children(node, "li"):
            self._parse_fill_item(item, mode="list")

    def _parse_fill_table(self, node: ElementNode) -> None:
        title = self.context.subsection
        if title in {"Questions", "Vocabulary", "Listening Comprehension"}:
            title = None
        self._parse_fill_item(node, mode="table", title=title)

    def _table_text_with_tokens(self, node: ElementNode, state: TokenState) -> str:
        """Render a table as readable rows while retaining answer placeholders."""

        def render(current: ElementNode | str) -> str:
            if isinstance(current, str):
                return current
            if current.tag in {"script", "style"}:
                return ""
            if current.tag == "et-blank":
                token = BLANK_TOKEN.format(state.blank_index)
                state.blank_index += 1
                return token
            if current.tag == "et-select":
                token = SELECT_TOKEN.format(state.select_index)
                state.select_index += 1
                return token
            if current.tag == "br":
                return " "
            if current.tag == "tr":
                cells = [
                    render(child).strip()
                    for child in element_children(current)
                    if child.tag in {"th", "td"}
                ]
                return " | ".join(cell for cell in cells if cell) + "\n"
            if current.tag in {"thead", "tbody", "tfoot"}:
                return "".join(
                    render(child)
                    for child in current.children
                    if isinstance(child, ElementNode)
                )
            if current.tag in {"p", "div", "li"}:
                return "".join(render(child) for child in current.children) + " "
            return "".join(render(child) for child in current.children)

        rendered = render(node)
        return "\n".join(
            re.sub(r"\s+", " ", line).strip()
            for line in rendered.splitlines()
            if line.strip()
        )

    def _parse_p_fill(self, node: ElementNode) -> None:
        # et-mobile-only 与 et-web-only 常并存同一段落：有 web-only 版本时跳过
        # mobile-only 副本，避免重复题
        anc = node.parent
        while anc is not None:
            if anc.tag == "et-mobile-only":
                par = anc.parent
                if par is not None and any(
                        any(descendants(sib, "et-blank"))
                        for sib in element_children(par, "et-web-only")):
                    return
                break
            anc = anc.parent
        self._parse_fill_item(node, mode="list")

    def _parse_fill_div(self, node: ElementNode) -> None:
        """Parse summary-style fill-in questions stored in <div noinput>.

        In the 6/1-2-2 page each summary is one noinput div containing an
        image and a single paragraph with several et-blank elements.  The
        list-item parser already handles the paragraph/token logic, so reuse
        it here instead of introducing a second answer-building path.
        """
        self._parse_fill_item(node, mode="list")

    def _parse_select(self, node: ElementNode) -> dict[str, Any]:
        options = [clean_text(node_text(item)) for item in descendants(node, "option")]
        key = (node.attrs.get("key") or "").strip()
        if not key.isdigit():
            raise ValueError(f"Invalid select answer key: {key!r}")
        index = int(key)
        if index < 1 or index > len(options):
            raise ValueError(
                f"Select answer index out of range: {key!r} for {len(options)} options"
            )
        return {"index": index, "answer": options[index - 1], "options": options}

    def _parse_fill_item(
        self,
        node: ElementNode,
        *,
        mode: str,
        title: str | None = None,
    ) -> None:
        blanks = [clean_text(node_text(item)) for item in descendants(node, "et-blank")]
        selections = [self._parse_select(item) for item in descendants(node, "et-select")]
        selection_answers = [item["answer"] for item in selections]
        sample = any(
            "blank-sample" in (item.attrs.get("class") or "").split()
            for item in descendants(node, "span")
        )

        state = TokenState()
        if mode == "table":
            raw_answer = self._table_text_with_tokens(node, state)
            if title:
                raw_question = f"{title}\n{raw_answer}"
            else:
                raw_question = raw_answer
            question_text = "\n".join(
                re.sub(r"\s+", " ", line).strip()
                for line in replace_tokens(
                    raw_question,
                    ["_____"] * len(blanks),
                    ["_____"] * len(selection_answers),
                ).splitlines()
                if line.strip()
            )
        else:
            paragraph_nodes = list(descendants(node, "p"))
            if not paragraph_nodes and node.tag == "p":
                paragraph_nodes = [node]   # _parse_p_fill 直接以 <p> 为节点
            paragraphs = [
                clean_text(text_with_tokens(paragraph, state))
                for paragraph in paragraph_nodes
            ]
            paragraphs = [paragraph for paragraph in paragraphs if paragraph]
            raw_answer = paragraphs[1] if len(paragraphs) > 1 else (
                paragraphs[0] if paragraphs else clean_text(text_with_tokens(node, state))
            )
            question_text = paragraphs[0] if paragraphs else None
            if len(paragraphs) == 1 and question_text:
                question_text = replace_tokens(
                    question_text,
                    ["_____"] * len(blanks),
                    ["_____"] * len(selection_answers),
                )

        # <et-blank block> 自由应答题：题干在 <p>，答案键在 block 内
        blk = next((d for d in descendants(node, "et-blank")
                    if "block" in d.attrs), None)
        if blk is not None and mode == "list":
            qtext = paragraphs[0] if paragraphs else clean_text(node_text(node))
            key = clean_text(node_text(blk))
            self._append_question({
                "type": "free_response",
                "question": qtext,
                "options": [],
                "answer": key,
                "answer_text": key,
            })
            return

        if not blanks and not selection_answers:
            if sample and question_text:
                self._append_question(
                    {
                        "type": "example",
                        "question": question_text,
                        "options": [],
                        "answer": None,
                        "answer_text": None,
                        "example": True,
                    }
                )
                return
            raise ValueError("Fill-in-the-blank question has no answer")

        rendered_answer = replace_tokens(raw_answer, blanks, selection_answers)
        complete_answer = (
            "\n".join(
                re.sub(r"\s+", " ", line).strip()
                for line in rendered_answer.splitlines()
                if line.strip()
            )
            if mode == "table"
            else clean_text(rendered_answer)
        )
        question: dict[str, Any] = {
            "type": "fill_blank",
            "question": question_text,
            "options": list(self.context.fill_options),
            "answer": blanks[0] if len(blanks) == 1 else (blanks or None),
            "answers": blanks,
            "answer_text": ", ".join(blanks),
            "complete_answer": complete_answer,
        }
        if selections:
            question["select_answers"] = selection_answers
            question["select_indices"] = [item["index"] for item in selections]
            question["select_options"] = [item["options"] for item in selections]
            question["selection_text"] = ", ".join(selection_answers)
        self._append_question(question)


class ExerciseParser:
    """Parse all sections in an SFLEP page using registered element handlers."""

    def __init__(self, page_url: str) -> None:
        self.page_url = page_url

    def parse(self, html: str) -> list[dict[str, Any]]:
        tree_parser = HtmlTreeParser()
        tree_parser.feed(html)
        tree_parser.close()
        item = first_descendant(tree_parser.root, "et-item") or tree_parser.root
        tabs = list(descendants(item, "tab"))
        targets = tabs or [item]
        sections: list[dict[str, Any]] = []
        for index, target in enumerate(targets):
            name = "Vocabulary" if tabs and index == 0 else (
                "Listening Comprehension" if tabs else "Questions"
            )
            sections.append(SectionParser(self.page_url, name).parse(target))
        return sections


def parse_questions(html: str, page_url: str) -> dict[str, Any]:
    sections = ExerciseParser(page_url).parse(html)
    return {
        "url": page_url,
        "sections": sections,
        "question_count": sum(len(section["questions"]) for section in sections),
    }


def _render_fill(item: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if item["options"]:
        lines.append(f"- 可选项：{'、'.join(item['options'])}")
    if item["answer_text"]:
        lines.append(f"- 答案：{item['answer_text']}")
    if item.get("selection_text"):
        lines.append(f"- 选择：{item['selection_text']}")
    if item.get("complete_answer"):
        lines.append(f"- 完整答案：{item['complete_answer']}")
    return lines


def _render_free(item: dict[str, Any]) -> list[str]:
    return [f"- 自由应答（答案键仅参考）：{item.get('answer_text') or ''}"]


def _render_example(item: dict[str, Any]) -> list[str]:
    return ["- 示例（不计入答案）：是"]


def _render_indexed(item: dict[str, Any]) -> list[str]:
    lines = [f"- {index}) {option}" for index, option in item["options"].items()]
    lines.append(f"- 答案：{item['answer_text']}")
    return lines


def _render_standard(item: dict[str, Any]) -> list[str]:
    lines = [f"- {letter}) {option}" for letter, option in item["options"].items()]
    lines.append(f"- 答案：{item['answer']}) {item['answer_text']}")
    return lines


def _render_phrase_choice(item: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if item.get("phrases"):
        lines.append(f"- 听到的短语：{'、'.join(item['phrases'])}")
    lines.extend(
        f"- {letter}) {option}" for letter, option in item["options"].items()
    )
    lines.append(f"- 答案：{item['answer']}) {item['answer_text']}")
    if item.get("complete_question"):
        lines.append(f"- 完整句子：{item['complete_question']}")
    return lines


def render_markdown(data: dict[str, Any]) -> str:
    renderers: dict[str, Callable[[dict[str, Any]], list[str]]] = {
        "fill_blank": _render_fill,
        "free_response": _render_free,
        "example": _render_example,
        "multi_select": _render_indexed,
        "indexed_choice": _render_indexed,
        "true_false_not_mentioned": _render_indexed,
        "phrase_choice": _render_phrase_choice,
    }
    lines = ["# SFLEP 题目与答案", "", f"来源：{data['url']}", ""]
    for section in data["sections"]:
        lines.extend([f"## {section['name']}", ""])
        if section.get("direction"):
            lines.extend([f"说明：{section['direction']}", ""])
        for item in section["questions"]:
            prefix = f"{item['number']}."
            if item["section"] not in {section["name"], item.get("question")}:
                prefix = f"{item['section']} {prefix}"
            question_text = item.get("question") or "（页面未提供单独题干）"
            lines.append(f"{prefix} {question_text}")
            renderer = renderers.get(item.get("type"), _render_standard)
            lines.extend(renderer(item))
            if item.get("audio"):
                lines.append(f"- 音频：{item['audio']}")
            lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default=DEFAULT_URL())
    parser.add_argument("-o", "--output", type=Path, help="写入 JSON/Markdown 文件")
    parser.add_argument(
        "--format", choices=("json", "markdown"), default="json", help="输出格式"
    )
    args = parser.parse_args()

    try:
        html, final_url = fetch_html(args.url)
        data = parse_questions(html, final_url)
    except (HTTPError, URLError, UnicodeError, ValueError) as exc:
        print(f"提取失败：{exc}", file=sys.stderr)
        return 1

    output = (
        json.dumps(data, ensure_ascii=False, indent=2)
        if args.format == "json"
        else render_markdown(data)
    )
    if args.output:
        args.output.write_text(
            output + ("\n" if not output.endswith("\n") else ""), encoding="utf-8"
        )
        print(f"已写入 {args.output}（共 {data['question_count']} 题）")
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
