#!/usr/bin/env python3
"""Static context-size measurement for agent definition trees.

Measures the size difference between two directory trees of agent context
files (e.g., `.agents/` vs `.agents-token-reduced/`), reporting per-file
and aggregate byte, line, word, and estimated-token counts, plus diff
statistics (lines unique to each side) for every file pair.

Token counts are ESTIMATES (bytes / 4, the standard heuristic for English
markdown). For exact tokenizer counts, pass the same trees through the
Claude API and read `usage.input_tokens`.

Usage:
    python3 tests/token-verification/measure-context.py DIR_A DIR_B
    python3 tests/token-verification/measure-context.py --concat PREFIX DIR_A DIR_B

DIR_A and DIR_B are required. Only `.md` files are measured. Files
present in one tree but not the other are reported as MISSING/ADDED.

With --concat PREFIX, writes PREFIX-a.md and PREFIX-b.md containing each
tree's concatenated contents (sorted relative path order), suitable for
exact tokenizer measurement via `claude -p --append-system-prompt-file`.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

BYTES_PER_TOKEN = 4  # heuristic estimate for English/markdown prose


def collect(tree: Path) -> dict[str, Path]:
    """Return {relative_path: absolute_path} for all .md files in a tree."""
    return {
        str(p.relative_to(tree)): p
        for p in sorted(tree.rglob("*.md"))
        if ".claude" not in p.parts  # skip harness artifact dirs
    }


def stats(path: Path) -> dict[str, int]:
    data = path.read_bytes()
    text = data.decode("utf-8", errors="replace")
    return {
        "bytes": len(data),
        "lines": text.count("\n") + (0 if text.endswith("\n") or not text else 1),
        "words": len(text.split()),
        "est_tokens": (len(data) + BYTES_PER_TOKEN - 1) // BYTES_PER_TOKEN,
    }


def diff_stats(a: Path, b: Path) -> dict[str, int]:
    """Lines unique to each side of a file pair."""
    la = a.read_text(encoding="utf-8", errors="replace").splitlines()
    lb = b.read_text(encoding="utf-8", errors="replace").splitlines()
    removed = added = 0
    for line in difflib.unified_diff(la, lb, lineterm="", n=0):
        if line.startswith("-") and not line.startswith("---"):
            removed += 1
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
    return {"lines_removed": removed, "lines_added": added}


def pct(old: int, new: int) -> str:
    if old == 0:
        return "n/a"
    return f"{(old - new) / old * 100:+.1f}%"


def concat(tree: Path, dest: Path) -> int:
    """Write the tree's concatenated contents to dest; return bytes written."""
    parts = [p.read_text(encoding="utf-8", errors="replace")
             for p in sorted(collect(tree).values())]
    data = "\n\n".join(parts)
    dest.write_text(data, encoding="utf-8")
    return len(data.encode("utf-8"))


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure the size difference between two agent "
                    "context trees (.md files only).")
    parser.add_argument("dir_a", type=Path, metavar="DIR_A",
                        help="first tree (baseline/original), e.g. .agents-old")
    parser.add_argument("dir_b", type=Path, metavar="DIR_B",
                        help="second tree (reduced/new), e.g. .agents")
    parser.add_argument("--concat", metavar="PREFIX", default=None,
                        help="write each tree's concatenated contents to "
                             "PREFIX-a.md and PREFIX-b.md, then exit")
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args(sys.argv[1:])

    for d in (args.dir_a, args.dir_b):
        if not d.is_dir():
            print(f"ERROR: not a directory: {d}", file=sys.stderr)
            return 1

    a_dir, b_dir = args.dir_a, args.dir_b

    if args.concat is not None:
        for tree, suffix in ((a_dir, "a"), (b_dir, "b")):
            dest = Path(f"{args.concat}-{suffix}.md")
            n = concat(tree, dest)
            print(f"{dest} <- {tree} ({n:,} bytes, {len(collect(tree))} files)")
        return 0

    files_a, files_b = collect(a_dir), collect(b_dir)
    all_keys = sorted(set(files_a) | set(files_b))

    rows = []
    totals = {k: 0 for k in ("a_bytes", "b_bytes", "a_lines", "b_lines",
                             "a_tokens", "b_tokens", "a_words", "b_words")}

    print(f"# Context Size Measurement: {a_dir.name}/ vs {b_dir.name}/\n")
    print(f"A = `{a_dir}/` ({len(files_a)} files) · B = `{b_dir}/` ({len(files_b)} files)")
    print(f"Token counts are estimates (bytes / {BYTES_PER_TOKEN}).")
    print(f"Reduction % = (A − B) / A; positive = B is smaller.\n")

    header = ("| File | A bytes | B bytes | Δbytes | A lines | B lines | "
              "A ~tok | B ~tok | Δ~tok | Diff (−/+) |")
    print(header)
    print("|" + "---|" * 10)

    for key in all_keys:
        pa, pb = files_a.get(key), files_b.get(key)
        if pa and pb:
            sa, sb = stats(pa), stats(pb)
            d = diff_stats(pa, pb)
            totals["a_bytes"] += sa["bytes"]; totals["b_bytes"] += sb["bytes"]
            totals["a_lines"] += sa["lines"]; totals["b_lines"] += sb["lines"]
            totals["a_words"] += sa["words"]; totals["b_words"] += sb["words"]
            totals["a_tokens"] += sa["est_tokens"]; totals["b_tokens"] += sb["est_tokens"]
            print(f"| {key} | {sa['bytes']:,} | {sb['bytes']:,} | {pct(sa['bytes'], sb['bytes'])} "
                  f"| {sa['lines']:,} | {sb['lines']:,} "
                  f"| {sa['est_tokens']:,} | {sb['est_tokens']:,} | {pct(sa['est_tokens'], sb['est_tokens'])} "
                  f"| {d['lines_removed']}/{d['lines_added']} |")
        elif pa:
            sa = stats(pa)
            print(f"| {key} | {sa['bytes']:,} | **MISSING** | — | {sa['lines']:,} | — "
                  f"| {sa['est_tokens']:,} | — | — | — |")
        else:
            sb = stats(pb)
            print(f"| {key} | — | {sb['bytes']:,} (ADDED) | — | — | {sb['lines']:,} "
                  f"| — | {sb['est_tokens']:,} | — | — |")

    print(f"| **TOTAL (shared scope)** | {totals['a_bytes']:,} | {totals['b_bytes']:,} "
          f"| {pct(totals['a_bytes'], totals['b_bytes'])} "
          f"| {totals['a_lines']:,} | {totals['b_lines']:,} "
          f"| {totals['a_tokens']:,} | {totals['b_tokens']:,} "
          f"| {pct(totals['a_tokens'], totals['b_tokens'])} | |")

    # Whole-tree totals including files missing from one side
    whole_a = sum(p.stat().st_size for p in files_a.values())
    whole_b = sum(p.stat().st_size for p in files_b.values())
    print()
    print(f"- Whole tree A: {whole_a:,} bytes in {len(files_a)} files "
          f"(includes A-only files)")
    print(f"- Whole tree B: {whole_b:,} bytes in {len(files_b)} files "
          f"(includes B-only files)")
    print(f"- Whole-tree byte reduction: {pct(whole_a, whole_b)} "
          f"(not like-for-like if file sets differ)")
    print(f"- Shared-scope word count: A {totals['a_words']:,} → B {totals['b_words']:,} "
          f"({pct(totals['a_words'], totals['b_words'])})")
    missing = sorted(set(files_a) - set(files_b))
    added = sorted(set(files_b) - set(files_a))
    if missing:
        print(f"- Files in A but NOT in B: {', '.join(missing)}")
    if added:
        print(f"- Files in B but NOT in A: {', '.join(added)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
