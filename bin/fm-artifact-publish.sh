#!/usr/bin/env bash
# fm-artifact-publish.sh - record that a skill produced a spec or artifact, so
# the Jacksparrow app's Specs tab lists it under that skill.
#
# A skill that writes a document (an architecture note, an implementation
# spec, a design review page) runs this once per document it finishes. It
# writes one small JSON record under state/artifacts/ naming the skill, the
# title and the file; it does not copy, move or change the document, never
# wakes firstmate, and makes no network call. Publishing the same file again
# replaces its earlier record, so a revised spec moves to the top.
#
# Usage:
#   fm-artifact-publish.sh --skill <name> [--title <title>] [--project <name>]
#                          [--task <id>] [--summary <one line>]
#                          [--kind spec|artifact|report] [--] <file>
#
# --skill    the producing skill, e.g. architecture, implementation-spec.
# --title    shown in the list; defaults to the document's first heading or
#            <title>, then the file name.
# --kind     spec for markdown, artifact for HTML, report for findings;
#            defaults from the file extension (.md spec, .html artifact).
# <file>     must exist and live inside this firstmate home, its projects
#            included, so the app can show it without reaching elsewhere.
#
# Prints the record id. Exit 2 on a usage error.
#
# Environment:
#   FM_HOME   operational home whose state/ receives the record.
set -euo pipefail

usage() { sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; }

skill="" title="" project="" task="" summary="" kind=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skill|--title|--project|--task|--summary|--kind)
      [ $# -ge 2 ] || { echo "fm-artifact-publish: $1 needs a value" >&2; exit 2; }
      name="${1#--}"; printf -v "$name" '%s' "$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "fm-artifact-publish: unknown option $1" >&2; exit 2 ;;
    *) break ;;
  esac
done
[ $# -eq 1 ] || { echo "fm-artifact-publish: give exactly one file" >&2; exit 2; }
file="$1"
case "$skill" in
  ''|*[!A-Za-z0-9._-]*) echo "fm-artifact-publish: --skill must be a name like architecture" >&2; exit 2 ;;
esac
case "$kind" in
  ''|spec|artifact|report) ;;
  *) echo "fm-artifact-publish: --kind must be spec, artifact or report" >&2; exit 2 ;;
esac
[ -f "$file" ] || { echo "fm-artifact-publish: no such file: $file" >&2; exit 2; }

home="${FM_HOME:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"

FM_PUB_HOME="$home" FM_PUB_FILE="$file" FM_PUB_SKILL="$skill" FM_PUB_TITLE="$title" \
FM_PUB_PROJECT="$project" FM_PUB_TASK="$task" FM_PUB_SUMMARY="$summary" FM_PUB_KIND="$kind" python3 - <<'PY'
import hashlib, json, os, re, sys, time
home = os.path.realpath(os.environ["FM_PUB_HOME"])
path = os.path.realpath(os.environ["FM_PUB_FILE"])
if os.path.commonpath([home, path]) != home:
    sys.exit("fm-artifact-publish: the file must live inside the firstmate home ({})".format(home))
kind = os.environ["FM_PUB_KIND"] or ("artifact" if path.lower().endswith((".html", ".htm")) else "spec")
title = os.environ["FM_PUB_TITLE"].strip()
if not title:
    with open(path, encoding="utf-8", errors="replace") as handle:
        head = handle.read(20000)
    match = re.search(r"^#\s+(.+)$", head, re.M) or re.search(r"<title>([^<]+)</title>", head, re.I)
    title = (match.group(1).strip() if match else os.path.basename(path))[:200]
out = os.path.join(home, "state", "artifacts")
os.makedirs(out, exist_ok=True)
record_id = hashlib.sha1(path.encode()).hexdigest()[:16]
record = {"schema": "fm-artifact.v1", "id": record_id,
          "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
          "skill": os.environ["FM_PUB_SKILL"], "kind": kind, "title": title,
          "path": os.path.relpath(path, home)}
for key in ("project", "task", "summary"):
    value = os.environ["FM_PUB_" + key.upper()].strip()
    if value:
        record[key] = value[:300]
tmp = os.path.join(out, "." + record_id + ".tmp")
with open(tmp, "w", encoding="utf-8") as handle:
    json.dump(record, handle)
os.replace(tmp, os.path.join(out, record_id + ".json"))
print(record_id)
PY
