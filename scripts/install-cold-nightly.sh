#!/bin/sh
# HUMAN ONLY, run on the night host (the Mini). Installs the nightly cold pass as a system LaunchDaemon (runs as the owner, survives a
# reboot with nobody logged in; a user LaunchAgent does not, see the thinning job). Needs sudo. Nothing runs until the VM is healthy:
# the pass reads InfluxDB through the Docker VM like cold-export.sh does.
#   scripts/install-cold-nightly.sh            (install and load)      scripts/install-cold-nightly.sh --remove
set -eu
cd "$(dirname "$0")/.."
LABEL=se.skylink.cold-nightly; DEST=/Library/LaunchDaemons/$LABEL.plist; ME=$(id -un); HERE=$(pwd)
if [ "${1:-}" = --remove ]; then sudo launchctl bootout system/$LABEL 2>/dev/null || true; sudo rm -f "$DEST"; echo removed; exit 0; fi
TMP=$(mktemp)
cat > "$TMP" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>UserName</key><string>$ME</string>
  <key>WorkingDirectory</key><string>$HERE</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$HERE/scripts/cold-nightly.sh</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>23</integer><key>Minute</key><integer>20</integer></dict>
  <key>StandardOutPath</key><string>$HERE/runs/cold-nightly-launchd.out</string>
  <key>StandardErrorPath</key><string>$HERE/runs/cold-nightly-launchd.out</string>
  <key>RunAtLoad</key><false/>
</dict></plist>
PL
sudo install -o root -g wheel -m 0644 "$TMP" "$DEST"; rm -f "$TMP"
sudo launchctl bootout system/$LABEL 2>/dev/null || true
sudo launchctl bootstrap system "$DEST"
echo "installed $DEST (runs 23:20 nightly as $ME)"; ls -l "$DEST"
