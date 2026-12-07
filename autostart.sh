#!/bin/sh
# Hintergrunddienst ein- oder ausschalten:  sh autostart.sh an | aus
set -eu
LABEL=de.invoicesorting.agent
DIR=$(cd "$(dirname "$0")" && pwd)
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/InvoiceSorting.log"
DOMAIN="gui/$(id -u)"

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
case "${1:-}" in
  aus) rm -f "$PLIST"; echo "Autostart aus."; exit 0 ;;
  an) ;;
  *) echo "Aufruf: sh autostart.sh an | aus"; exit 1 ;;
esac

PYTHON=$(command -v python3)
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PLIST_END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PYTHON</string><string>-u</string><string>$DIR/invoice_sorter.py</string><string>--watch</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PLIST_END
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "Autostart an: neue Mails werden sofort verarbeitet. Protokoll: $LOG"
