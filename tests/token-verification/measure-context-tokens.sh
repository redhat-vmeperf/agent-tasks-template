#!/usr/bin/env bash
# Exact tokenizer measurement for agent context trees.
#
# Measures the true token count of each directory tree by passing its
# concatenated contents through the Claude API as a system prompt and
# reading usage.input_tokens. Three API calls total (one per tree plus
# one baseline for prompt overhead), so cost is ~2x the tree sizes in
# input tokens on the chosen model.
#
# Usage:
#   bash tests/token-verification/measure-context-tokens.sh MODEL DIR_A DIR_B
#
#   MODEL   Claude model for the API calls (e.g. haiku, sonnet, opus)
#   DIR_A   First agent context tree (baseline/original)
#   DIR_B   Second agent context tree (reduced/new)
#
# All three arguments are required; the script exits with usage if any
# is missing.
#
# Prerequisites: claude, jq, python3 (for measure-context.py --concat)
#
# Note: This script invokes the claude CLI, which may be blocked by
# security hooks when run from inside an agent session (ai-guardian
# tool_permission). Run it from a plain terminal in that case.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
    echo "Usage: bash tests/token-verification/measure-context-tokens.sh MODEL DIR_A DIR_B" >&2
    echo "" >&2
    echo "  MODEL   Claude model for the API calls (e.g. haiku, sonnet, opus)" >&2
    echo "  DIR_A   First agent context tree (baseline/original)" >&2
    echo "  DIR_B   Second agent context tree (reduced/new)" >&2
    exit 1
}

if [[ $# -ne 3 ]]; then
    if [[ $# -lt 3 ]]; then
        echo "ERROR: missing required arguments (got $#, need 3)." >&2
    else
        echo "ERROR: too many arguments (got $#, need 3)." >&2
    fi
    usage
fi

MODEL="$1"
DIR_A="$2"
DIR_B="$3"

for d in "$DIR_A" "$DIR_B"; do
    if [[ ! -d "$d" ]]; then
        echo "ERROR: not a directory: $d" >&2
        exit 1
    fi
done

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

# SEC-001 mitigation: prompt and file contents are passed via stdin/files,
# never through shell interpolation.
PROMPT='Reply with the single word OK.'

run_count() {
    local label="$1" outfile="$2"
    shift 2
    local cli_args=( -p --output-format json --model "$MODEL" --bare
                     --tools "" --no-session-persistence "$@" )
    printf '%s' "$PROMPT" | claude "${cli_args[@]}" > "$outfile" 2>"$outfile.stderr"
    # Total input = fresh + cache-written + cache-read tokens. Cached
    # tokens are still input tokens the model processes, so context SIZE
    # must count them; reading only .usage.input_tokens breaks the math
    # whenever part of the prompt is served from cache.
    local tokens
    tokens=$(jq '(.usage.input_tokens // 0)
               + (.usage.cache_creation_input_tokens // 0)
               + (.usage.cache_read_input_tokens // 0)' "$outfile")
    echo "$label: $tokens total input tokens"
    echo "$tokens"
}

echo "========================================"
echo "Context Token Measurement (exact)"
echo "========================================"
echo "Model:  $MODEL"
echo "Tree A: $DIR_A"
echo "Tree B: $DIR_B"
echo ""

# Build concatenated context files (sorted path order, .md files only)
python3 "$SCRIPT_DIR/measure-context.py" --concat "$WORK_DIR/context" "$DIR_A" "$DIR_B" >/dev/null

# Baseline: prompt overhead without any system-prompt file
BASE=$(run_count "Baseline (prompt only)" "$WORK_DIR/base.json" | tail -1)

# Tree A and Tree B with the concatenated context as system prompt
TOK_A=$(run_count "Tree A  ($DIR_A)" "$WORK_DIR/tree-a.json" \
    --append-system-prompt-file "$WORK_DIR/context-a.md" | tail -1)
TOK_B=$(run_count "Tree B  ($DIR_B)" "$WORK_DIR/tree-b.json" \
    --append-system-prompt-file "$WORK_DIR/context-b.md" | tail -1)

NET_A=$((TOK_A - BASE))
NET_B=$((TOK_B - BASE))

echo ""
echo "========================================"
echo "RESULTS"
echo "========================================"
echo "Prompt overhead (baseline): $BASE tokens"
echo "Tree A net tokens:          $NET_A"
echo "Tree B net tokens:          $NET_B"
echo "Reduction:                  $((NET_A - NET_B)) tokens"
if [[ "$NET_A" -gt 0 ]]; then
    echo "Reduction pct:              $(python3 -c "print(f'{($NET_A - $NET_B) / $NET_A * 100:+.1f}%')")"
fi
echo ""
echo "Note: Trees must contain the same file set for a like-for-like"
echo "comparison. Files missing from one side are counted on the side"
echo "that has them (see measure-context.py for the file-level diff)."
echo ""
echo "Token counts include cached and cache-written tokens, so prompt"
echo "caching does not affect the measurement — repeated runs yield the"
echo "same totals. Counts reflect the tokenizer of MODEL, which differs"
echo " slightly between models."
