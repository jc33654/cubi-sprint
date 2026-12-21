#!/bin/bash
# Install or update sprint from GitHub Releases: the plugin folder (Cubi loads it from there, and the
# browser version runs from it), the handback a restricted Claude Code session may run, and the
# Sprint app that opens the browser version.
#
#   curl -fsSL https://raw.githubusercontent.com/jc33654/cubi-sprint/main/scripts/install.sh | bash
#   SPRINT_VERSION=v0.1.0 bash install.sh               a specific release instead of the latest
#   SPRINT_LOCAL_ZIP=dist/sprint.zip bash install.sh    a zip from scripts/build.sh, no download
#     (its .sha256, which build.sh writes next to it, must be there too)
#
# Everything runs inside main() so a half-downloaded script does nothing. Nothing is put in place
# until every new piece has been unpacked, built and checked somewhere else; what is replaced goes
# to a temporary folder, never deleted. The data folder (~/Library/Application Support/cubi/sprint)
# is never touched.
set -euo pipefail

REPO="jc33654/cubi-sprint"
DEST="$HOME/Library/Application Support/cubi/plugins/sprint"
HANDBACK="$HOME/.config/cubi-sprint/bin/sprint-handback"
APP="$HOME/Applications/Sprint.app"
APP_ID="cc.dotdot.cubi-sprint"
# Exactly what scripts/build.sh packs (it reads this list).
FILES='sprint/LICENSE
sprint/app/Sprint.applescript
sprint/app/Sprint.icns
sprint/autopush.py
sprint/bin/sprint-app
sprint/bin/sprint-handback
sprint/bridge.js
sprint/cadence.py
sprint/card.py
sprint/common.py
sprint/cubi-kit.js
sprint/estimate_comment.py
sprint/estimates.py
sprint/handback.py
sprint/hours.py
sprint/index.html
sprint/item_actions.py
sprint/items.py
sprint/jira.py
sprint/jira_run.py
sprint/launch.py
sprint/manifest.json
sprint/panel.py
sprint/progress.py
sprint/reassign.py
sprint/remind.py
sprint/review.py
sprint/reviews.py
sprint/serve.py
sprint/sprint.py
sprint/sprints.py
sprint/store.py
sprint/ticker.py
sprint/tickets.py
sprint/timers.py
sprint/worklog.py'

main() {
  if [ "$(uname -s)" != "Darwin" ]; then
    echo "sprint 只能裝在 macOS" >&2
    exit 1
  fi

  local work zip base plugin found app_id pattern running
  work="$(mktemp -d -t sprint-install)"
  # Not installed (any non-zero end from here on, a refusal or a failed command): one more line, where
  # this attempt's files are, so they can be looked at. The success path prints its own (at the end).
  trap "rc=\$?; if [ \"\$rc\" -ne 0 ]; then echo \"這次的暫存檔在 ${work}（系統過幾天會自己清掉）\" >&2; fi" EXIT
  zip="$work/sprint.zip"

  if [ -n "${SPRINT_LOCAL_ZIP:-}" ]; then
    zip="$SPRINT_LOCAL_ZIP"
  else
    if [ -n "${SPRINT_VERSION:-}" ]; then
      base="https://github.com/$REPO/releases/download/$SPRINT_VERSION"
    else
      base="https://github.com/$REPO/releases/latest/download"
    fi
    echo "下載 $base/sprint.zip"
    curl -fsSL --retry 3 -o "$zip" "$base/sprint.zip"
    curl -fsSL --retry 3 -o "$zip.sha256" "$base/sprint.zip.sha256"
  fi

  # Integrity only: the checksum comes from the same release as the zip, so it catches a damaged
  # download, not a replaced release (README「安全」).
  if [ ! -f "$zip.sha256" ]; then
    echo "找不到 ${zip}.sha256，沒有安裝" >&2
    exit 1
  fi
  if [ "$(shasum -a 256 "$zip" | cut -d' ' -f1)" != "$(cut -d' ' -f1 "$zip.sha256")" ]; then
    echo "完整性校驗失敗：sprint.zip 跟 sprint.zip.sha256 對不上，沒有安裝" >&2
    exit 1
  fi

  # Before unpacking: no entry may leave the folder it is unpacked into.
  if zipinfo -1 "$zip" | grep -E -q '(^/|(^|/)\.\.(/|$))'; then
    echo "zip 裡有指向外面的路徑，沒有安裝" >&2
    exit 1
  fi
  ditto -x -k "$zip" "$work/unpacked"
  if [ -n "$(find "$work/unpacked" -type l)" ]; then
    echo "zip 裡有捷徑（symlink），沒有安裝" >&2
    exit 1
  fi
  found="$(cd "$work/unpacked" && find . -type f | sed 's#^\./##' | LC_ALL=C sort)"
  if [ "$found" != "$FILES" ]; then
    echo "zip 的內容不是 sprint 該有的檔案，沒有安裝。裡面是：" >&2
    echo "$found" >&2
    exit 1
  fi
  plugin="$work/unpacked/sprint"
  # Not notarized: a zip saved by a browser would carry the quarantine flag into the plugin folder.
  xattr -dr com.apple.quarantine "$plugin" 2>/dev/null || true

  # The Sprint app, built here from the script in the zip (osacompile is part of macOS), so it never
  # was downloaded: no quarantine. Signed ad hoc again after its identifier is set.
  # Their chatter ("replacing existing signature") is shown only when they fail.
  if ! said="$(osacompile -s -o "$work/Sprint.app" "$plugin/app/Sprint.applescript" 2>&1)"; then
    echo "$said" >&2
    echo "Sprint app 編譯失敗，沒有安裝" >&2
    exit 1
  fi
  # Sprint's own icon (scripts/icon.swift draws it). osacompile's asset catalog, named by
  # CFBundleIconName, wins over applet.icns, so both go; the Dock is left alone.
  cp "$plugin/app/Sprint.icns" "$work/Sprint.app/Contents/Resources/applet.icns"
  rm -f "$work/Sprint.app/Contents/Resources/Assets.car"
  if /usr/libexec/PlistBuddy -c "Print :CFBundleIconName" "$work/Sprint.app/Contents/Info.plist" >/dev/null 2>&1; then
    /usr/libexec/PlistBuddy -c "Delete :CFBundleIconName" "$work/Sprint.app/Contents/Info.plist"
  fi
  # osacompile on this macOS writes no identifier; one that does gets it replaced.
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $APP_ID" "$work/Sprint.app/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $APP_ID" "$work/Sprint.app/Contents/Info.plist"
  if ! said="$(codesign --force --sign - "$work/Sprint.app" 2>&1)"; then
    echo "$said" >&2
    echo "Sprint app 簽章失敗，沒有安裝" >&2
    exit 1
  fi
  if ! said="$(codesign --verify --strict "$work/Sprint.app" 2>&1)"; then
    echo "$said" >&2
    echo "Sprint app 簽章驗證失敗，沒有安裝" >&2
    exit 1
  fi
  # A Sprint.app that is not ours stays as it is, and nothing is installed.
  if [ -e "$APP" ]; then
    app_id="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$APP/Contents/Info.plist" 2>/dev/null)" || app_id=""
    if [ "$app_id" != "$APP_ID" ]; then
      echo "$APP 已經存在，而且不是 sprint 的 app（${app_id:-讀不到它的識別碼}）。沒有安裝；把它改名或移走後再執行一次" >&2
      exit 1
    fi
  fi

  # A running browser version runs from the plugin folder: moved aside under it, it would go on
  # running the old code from the temp folder (ticks included) until the system clears that. Its
  # command line names the plugin's serve.py, whatever data folder it uses.
  pattern="$(printf '%s' "$DEST/serve.py" | sed 's/[][\\.*^$+?(){}|]/\\&/g')"
  running=0
  pgrep -U "$(id -u)" -f -- "$pattern" >/dev/null || running=$?
  if [ "$running" -eq 0 ]; then
    echo "瀏覽器版的 sprint 正在跑（Sprint app 或終端機裡的 serve.py）。先結束它再執行一次；沒有安裝" >&2
    exit 1
  elif [ "$running" -ne 1 ]; then
    echo "查不了瀏覽器版的 sprint 有沒有在跑（pgrep 回 ${running}），沒有安裝" >&2
    exit 1
  fi

  # Each checked piece takes its place whole; what it replaces goes to $work, and the plugin folder
  # comes back if its move fails. $work stays in the per-user temp folder: mktemp -t uses
  # _CS_DARWIN_USER_TEMP_DIR, not $TMPDIR.
  if [ -d "$DEST" ]; then echo "更新 sprint 套件"; else echo "安裝 sprint 套件"; fi
  mkdir -p "$(dirname "$DEST")"
  if [ -e "$DEST" ]; then mv "$DEST" "$work/previous"; fi
  if ! mv "$plugin" "$DEST"; then
    if [ -e "$work/previous" ]; then mv "$work/previous" "$DEST"; fi
    echo "放進 plugins 資料夾失敗，原本的套件已放回" >&2
    exit 1
  fi

  # The handback lives where an allow rule can name it (no space in the path); it finds the plugin
  # on its own (PLUGIN in it, ~ expanded when it runs), so it is copied as it is.
  mkdir -p "$(dirname "$HANDBACK")"
  # One that differs (an earlier version, an edited copy, a symlink) is moved aside, and said so.
  if [ -L "$HANDBACK" ] || { [ -e "$HANDBACK" ] && ! cmp -s "$HANDBACK" "$DEST/bin/sprint-handback"; }; then
    mv "$HANDBACK" "$work/sprint-handback.previous"
    echo "${HANDBACK} 跟這一版不同，換成這一版；原本的在 $work/sprint-handback.previous"
  fi
  if [ ! -e "$HANDBACK" ]; then
    cp "$DEST/bin/sprint-handback" "$HANDBACK.new"
    mv "$HANDBACK.new" "$HANDBACK"
  fi
  chmod 755 "$HANDBACK"

  mkdir -p "$(dirname "$APP")"
  if [ -e "$APP" ]; then mv "$APP" "$work/Sprint.app.previous"; fi
  mv "$work/Sprint.app" "$APP"

  cat <<EOF
sprint 裝好了：
  套件：${DEST}
  Sprint app：${APP}（打開就在瀏覽器開面板；結束它就停止。Sprint 開著的話，先結束再打開才是新版）
有 Cubi：Cubi 開著的話到設定頁「插件 → 重新載入」，從選單列打開 Sprint 面板。
沒有 Cubi：打開「應用程式」裡的 Sprint。
第一次用要先設定 Jira 帳號（README「Jira 設定」）。
換下來的舊版與安裝用的暫存檔在 ${work}（系統過幾天會自己清掉）。
EOF
}

main "$@"
