#!/bin/sh
# Packs sprint as a release asset: <out>/sprint.zip, with exactly the files install.sh's FILES lists
# (read from install.sh: one list), and <out>/sprint.zip.sha256. Python, HTML and one AppleScript
# source: nothing to compile or sign. The tests are not run here (scripts/check.sh is; release.yml
# runs both). Only committed work goes out; --try packs the working tree as it is, a local try.
#
#   sh scripts/build.sh [--try] <out folder>
set -eu
try=no
if [ "${1:-}" = --try ]; then try=yes; shift; fi
[ $# -eq 1 ] || { echo "用法：sh scripts/build.sh [--try] <輸出資料夾>" >&2; exit 64; }
repo="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
out="$(cd "$1" && pwd)"
cd "$repo"

if [ -n "$(git status --porcelain)" ]; then
  if [ $try = yes ]; then
    echo "⚠ 有還沒 commit 的改動：只能自己試，不能拿去發佈"
  else
    echo "✘ 有還沒 commit 的改動；先 commit，或加 --try 自己試：" >&2
    git status --short >&2
    exit 1
  fi
fi

listed="$(sed -n "/^FILES='/,/'\$/p" scripts/install.sh | sed "s/^FILES='//; s/'\$//")"
# What the repo has that a user needs: everything but the repo's own tooling, tests and docs.
present="$(find . -path ./.git -prune -o \( -type f -o -type l \) -print | sed 's#^\./##' \
  | grep -v -E '^(\.github|scripts|tests|docs|dist)/|^(README\.md|\.gitignore)$|(^|/)(__pycache__/|\.DS_Store$)' \
  | sed 's#^#sprint/#' | LC_ALL=C sort)"
if [ "$present" != "$listed" ]; then
  echo "✘ install.sh 的 FILES 跟要發佈的檔案不一樣。FILES：" >&2
  echo "$listed" >&2
  echo "這個 repo 有的：" >&2
  echo "$present" >&2
  exit 1
fi
if [ -n "$(find . -path ./.git -prune -o -type l -print)" ]; then
  echo "✘ repo 裡有 symlink，install.sh 會拒絕" >&2
  exit 1
fi

stage="$(mktemp -d -t sprint-build)/sprint"
echo "$listed" | while IFS= read -r f; do
  mkdir -p "$(dirname "$stage/${f#sprint/}")"
  cp "${f#sprint/}" "$stage/${f#sprint/}"
done

# Nothing from the build machine (its home folder, where the repo is) may go out.
leaked="$(grep -r -l -F -e "$HOME" -e "$repo" "$stage" || [ $? -eq 1 ])"
if [ -n "$leaked" ]; then
  echo "✘ 這些檔案含有這台機器的路徑：" >&2
  echo "$leaked" >&2
  exit 1
fi

rm -f "$out/sprint.zip" "$out/sprint.zip.sha256"
# Files only: no resource forks, extended attributes, quarantine or ACLs from the build machine.
ditto -c -k --norsrc --noextattr --noqtn --noacl --keepParent "$stage" "$out/sprint.zip"
(cd "$out" && shasum -a 256 sprint.zip > sprint.zip.sha256)
echo "✔ $out/sprint.zip"
cat "$out/sprint.zip.sha256"
