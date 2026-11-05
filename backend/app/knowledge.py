"""Knowledge-base search: BM25 over FAQ entries and document passages.

Latin words and digits are whole tokens; CJK runs become character bigrams, which works without a word segmenter.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass

from .models import KnowledgeItem

CHUNK_CHARS = 400
TOP_K = 6
_K1, _B = 1.5, 0.75
_RUN = re.compile(r"[a-z0-9]+|[぀-ヿ㐀-鿿豈-﫿가-힯]+")


@dataclass
class Passage:
    item_id: int
    kind: str  # faq | doc
    title: str
    text: str
    verbatim: bool = False


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for run in _RUN.findall(text.lower()):
        if run.isascii() or len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def chunk(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Group paragraphs into passages of roughly `size` characters; split paragraphs that are longer."""
    chunks: list[str] = []
    current = ""
    for para in (p.strip() for p in re.split(r"\n\s*\n|\r\n\s*\r\n", text or "")):
        if not para:
            continue
        while len(para) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(para[:size])
            para = para[size:]
        if current and len(current) + len(para) + 1 > size:
            chunks.append(current)
            current = ""
        current = f"{current}\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


def passages(items: list[KnowledgeItem]) -> list[Passage]:
    out: list[Passage] = []
    for item in items:
        if not item.enabled:
            continue
        if item.kind == "faq":
            out.append(Passage(item.id, "faq", item.title, item.content, item.verbatim))
        else:
            out.extend(Passage(item.id, "doc", item.title, part) for part in chunk(item.content))
    return out


def search(items: list[KnowledgeItem], query: str, k: int = TOP_K) -> list[tuple[Passage, float]]:
    docs = passages(items)
    q_terms = set(tokenize(query))
    if not docs or not q_terms:
        return []
    # Titles (FAQ questions, document names) count twice: they say what the passage is about.
    bags = [Counter(tokenize(f"{p.title} {p.title} {p.text}")) for p in docs]
    lengths = [sum(b.values()) for b in bags]
    avg_len = sum(lengths) / len(lengths) or 1
    n = len(docs)
    df = Counter(term for bag in bags for term in bag if term in q_terms)

    scored: list[tuple[Passage, float]] = []
    for p, bag, length in zip(docs, bags, lengths):
        score = 0.0
        for term in q_terms:
            tf = bag.get(term, 0)
            if tf:
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * tf * (_K1 + 1) / (tf + _K1 * (1 - _B + _B * length / avg_len))
        if score > 0:
            scored.append((p, score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:k]
