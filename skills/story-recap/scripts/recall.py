"""Locate a stopping point or literal phrases in selected UTF-8 Markdown drafts."""
import argparse
import re
import stat
import sys
from pathlib import Path

PROGRESS = "项目进度.md"
INDEX = "会话索引.md"
DRAFT = r"(?:故事|正文|章节|设定|人物|玩法|英语玩法设计|卡牌战斗|美术|音乐|draft-|chapter-|lore-)[\w《》· -]*\.md"
LINK = re.compile(r"(?<!!)\[[^\]]*\]\((" + DRAFT + r")(?:#[^)]+)?\)")
STOP = re.compile(r"^\*\*正文停在\*\*\s*\[[^]]+\]\((" + DRAFT + r")#([^)]+)\).*?末句「(.+?)」")


def read(root, name):
    path = root / name
    if name not in (INDEX, PROGRESS) and not re.fullmatch(DRAFT, name):
        raise ValueError("无法识别的稿件名")
    flags = getattr(path.lstat(), "st_file_attributes", 0)
    if flags & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or path.is_symlink() or not path.is_file():
        raise ValueError(f"跳过非常规来源 {name}")
    return path.read_text(encoding="utf-8-sig").splitlines()


def rows(lines):
    """Preserve physical line numbers. Ignore code samples, link targets and standalone images."""
    heading, fence = "", ""
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = ""
            continue
        start = re.match(r"^([~]{3,}|[\x60]{3,})", line)
        if start:
            fence = start[1]
        elif re.match(r"^#{1,6}\s+", line):
            heading = line.split(maxsplit=1)[1]
            yield n, heading, ""
        elif line == "---":
            heading = ""
            yield n, heading, ""
        elif line and not line.startswith("!["):
            yield n, heading, re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", line)


def is_note(raw, text):
    """Ignore attribution and standalone artwork references, never trailing prose."""
    return text.startswith(("**用户原文", "**作者原文")) or bool(
        re.fullmatch(r"相关美术稿见\[[^\]]+\]\([^)]+\)[。.]?", raw.strip())
    )


def resume(root):
    lines = read(root, PROGRESS)
    stops = [(n, STOP.match(lines[n-1].strip())) for n, _, line in rows(lines)
             if line.startswith("**正文停在**")]
    if len(stops) != 1 or not stops[0][1]:
        raise ValueError("正文停点缺失、重复或格式变化，请核对项目进度和原稿")
    at, marker = stops[0]
    file, anchor, ending = marker.groups()
    raw = read(root, file)
    source = list(rows(raw))
    starts = [i for i, (_, title, text) in enumerate(source) if title == anchor and not text]
    if len(starts) != 1:
        raise ValueError(f"{file} 的章节「{anchor}」缺失或重名，请回查")
    paragraphs = []
    for n, _, text in source[starts[0]+1:]:
        if not text:
            break
        if is_note(raw[n-1], text):
            continue
        paragraphs.append((n, text))
    if not paragraphs or not paragraphs[-1][1].endswith(ending):
        raise ValueError(f"{PROGRESS}:{at} 的末句与 {file}「{anchor}」篇末不符，请回查")
    print(f"{PROGRESS}:{at}  {lines[at-1]}")
    for n, text in paragraphs[-2:]:
        print(f"{file}:{n}  [{anchor}] {text}")


def snippet(line, terms):
    if len(line) <= 260 or len(line.lower()) != len(line):
        return line
    # Keep distant hits in separate windows, so a clipped term is never silently counted.
    spans = []
    for start, size in sorted((line.lower().index(t), len(t)) for t in terms):
        left, right = max(0, start - 60), min(len(line), start + size + 120)
        if spans and left <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(right, spans[-1][1]))
        else:
            spans.append((left, right))
    body = "…".join(line[a:b] for a, b in spans)
    return ("…" if spans[0][0] else "") + body + ("…" if spans[-1][1] < len(line) else "")


def through_scene(root, ref, terms, limit):
    """Use document order in one draft. No implicit fallback to the project index."""
    file, sep, title = ref.partition("#")
    if not sep or not title.strip() or not re.fullmatch(DRAFT, file):
        raise ValueError("请使用根目录稿件名和唯一章节名，例如 章节-渡口支线.md#候船")
    lines = read(root, file)
    source = list(rows(lines))
    starts = [i for i, (_, heading, text) in enumerate(source)
              if heading == title and not text]
    if len(starts) != 1:
        raise ValueError("指定章节缺失或重名，请核对标题")
    start = starts[0]
    level = len(lines[source[start][0] - 1].strip().split()[0])
    end = len(source)
    for i in range(start + 1, len(source)):
        n, heading, text = source[i]
        if not text and (not heading or len(lines[n - 1].strip().split()[0]) <= level):
            end = i
            break
    if not terms:
        tail = [(n, h, text) for n, h, text in source[start+1:end]
                if text and not is_note(lines[n-1], text)]
        if not tail:
            raise ValueError("该节没有可定位的正文")
        for n, h, text in tail[-2:]:
            print(f"{file}:{n}  [{h}] {text}")
        return 0
    hits = matching(file, source[:end], terms)
    return show(hits, terms, limit, [])


def matching(file, source, terms):
    hits = []
    for n, title, line in source:
        if file == PROGRESS and title != "故事续写与待定问题":
            continue
        lower = line.lower()
        found = {q for q in terms if q in lower}
        if found:
            hits.append((file, n, title, line, found))
    return hits


def locate(root, terms, limit):
    index = read(root, INDEX)
    links = (name for n, _, text in rows(index) if text
             for name in LINK.findall(index[n-1]))
    files = list(dict.fromkeys(links))
    if not files:
        raise ValueError("会话索引没有可查的创作稿，请核对文件名或范围")
    hits, warnings = [], []
    for file in [*files, PROGRESS]:
        try:
            lines = read(root, file)
        except (OSError, UnicodeError, ValueError) as err:
            warnings.append(f"{file} 未查到，{err}")
            continue
        hits.extend(matching(file, rows(lines), terms))
    return show(hits, terms, limit, warnings)


def show(hits, terms, limit, warnings):
    # Cover distinct terms, then sources and sections. Ranking never determines canon.
    seen, sections, covered = set(), set(), set()
    def score(hit):
        file, _, title, _, found = hit
        fresh = found - covered
        # Keep progress as a fallback when no draft covers a missing term.
        return (bool(fresh) and file != PROGRESS, len(fresh), file != PROGRESS,
                len(found), file not in seen, (file, title) not in sections)
    while hits and limit:
        hit = max(hits, key=score)
        hits.remove(hit)
        file, n, title, line, found = hit
        print(f"{file}:{n}  [{title or '卷首'}] {snippet(line, found)}")
        covered.update(found)
        seen.add(file)
        sections.add((file, title))
        limit -= 1
    if not seen:
        print("本次未找到匹配段落，仍可能有相关设定。请换词或查原始会话。")
    elif terms - covered:
        print("本页未展示 " + "、".join(sorted(terms - covered)))
    for warning in warnings:
        print(warning, file=sys.stderr)
    return 3 if warnings else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读查找创作稿正文片段，结果仅供定位，采用状态需回查。")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="稿件目录，默认当前工作目录")
    parser.add_argument("terms", nargs="*", help="一个或多个原文短语，按字面匹配")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true", help="对照最新正文停点与原稿")
    mode.add_argument("--at", metavar="稿件.md#章节", help="仅查这份稿件截至该节的片段，不给词时显示该节末尾")
    parser.add_argument("--limit", type=int, default=5, choices=range(1, 21))
    args = parser.parse_args(argv)
    terms = {word.lower().strip() for word in args.terms if word.strip()}
    if (args.resume and terms) or (not args.resume and not terms and args.at is None):
        parser.error("请输入检索短语，使用 --at，或单独使用 --resume")
    try:
        if args.at is not None:
            return through_scene(args.root, args.at, terms, args.limit)
        if args.resume:
            resume(args.root)
            return 0
        return locate(args.root, terms, args.limit)
    except (OSError, UnicodeError, ValueError) as err:
        print(f"未能可靠定位，{err}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
