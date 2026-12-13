"""Translates the Turkish messages stored in saved result files to English.

The library messages were translated to English in version 3.2. Result files
written earlier keep the Turkish strings (certificate reasons, notes, warnings).
This tool rewrites every JSON file under the given folders, replacing each
string value that equals a former Turkish message, or matches one of its
templates, with the English message. Numbers and all other values are left
unchanged. The mapping comes from the translation maps of the source change
(old literal or f-string template -> new one).

Usage:
    python tools/translate_saved_results.py tools/translation_maps/*.json -- examples
    python tools/translate_saved_results.py ... -- folder --check   (report only)
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

TURKISH = re.compile("[çğışöüÇĞİŞÖÜ]")
# Fragments of the equation strings (parametric forms followed by a Turkish tail).
FRAGMENTS = {"; yön ": "; direction ", "; tam kapalı halka": "; full closed ring"}
FIELD = re.compile(r"\{([^{}]*)\}")


def template_regex(template: str) -> tuple[re.Pattern, list[str]]:
    """Regex for an f-string template; returns the pattern and its placeholder names."""
    parts, names, last = [], [], 0
    for match in FIELD.finditer(template):
        parts.append(re.escape(template[last : match.start()]))
        parts.append("(.*?)")
        names.append(match.group(1))
        last = match.end()
    parts.append(re.escape(template[last:]))
    return re.compile("^" + "".join(parts) + "$", re.S), names


def build(maps: list[Path]) -> tuple[dict, list]:
    plain, templates = {}, []
    for path in maps:
        for old, new in json.loads(path.read_text(encoding="utf-8")).items():
            if FIELD.search(old):
                pattern, names = template_regex(old)
                fields = [m.group(1) for m in FIELD.finditer(new)]
                templates.append((pattern, names, new, fields))
            else:
                plain[old] = new
    # Longer templates first, so that a specific message wins over a generic one.
    templates.sort(key=lambda t: -len(t[0].pattern))
    return plain, templates


def translate(text: str, plain: dict, templates: list) -> str | None:
    if text in plain:
        return plain[text]
    for pattern, names, new, fields in templates:
        match = pattern.match(text)
        if not match:
            continue
        values = dict(zip(names, match.groups(), strict=True))
        if not set(fields) <= set(values):
            continue
        return FIELD.sub(lambda m, v=values: v[m.group(1)], new)
    if any(fragment in text for fragment in FRAGMENTS):
        for old, new in FRAGMENTS.items():
            text = text.replace(old, new)
        if not TURKISH.search(text):
            return text
    # Messages joined with "; " (several reasons in one string).
    if "; " in text:
        parts = text.split("; ")
        done = [translate(part, plain, templates) for part in parts]
        if all(done):
            return "; ".join(done)
    return None


def main() -> None:
    arguments = sys.argv[1:]
    split = arguments.index("--")
    maps = [Path(a) for a in arguments[:split]]
    rest = arguments[split + 1 :]
    check = "--check" in rest
    folders = [Path(a) for a in rest if a != "--check"]
    plain, templates = build(maps)
    left, changed_files, changed = Counter(), 0, 0
    for folder in folders:
        for path in sorted(folder.rglob("*.json")):
            raw = path.read_text(encoding="utf-8")
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            count = 0

            def walk(value):
                nonlocal count
                if isinstance(value, dict):
                    return {k: walk(v) for k, v in value.items()}
                if isinstance(value, list):
                    return [walk(v) for v in value]
                if isinstance(value, str) and TURKISH.search(value):
                    new = translate(value, plain, templates)
                    if new is None:
                        left[value] += 1
                        return value
                    count += 1
                    return new
                return value

            data = walk(data)
            if not count:
                continue
            changed += count
            changed_files += 1
            if check:
                continue
            lines = raw.splitlines()
            indent = None
            if len(lines) > 1:
                indent = len(lines[1]) - len(lines[1].lstrip(" ")) or None
            ascii_only = raw.isascii()
            text = json.dumps(data, indent=indent, ensure_ascii=ascii_only)
            path.write_text(text + ("\n" if raw.endswith("\n") else ""), encoding="utf-8")
    print(f"strings translated: {changed} in {changed_files} files")
    print(f"untranslated distinct strings: {len(left)} ({sum(left.values())} occurrences)")
    for text, count in left.most_common(25):
        print(count, text[:120])


if __name__ == "__main__":
    main()
