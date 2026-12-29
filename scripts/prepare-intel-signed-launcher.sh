#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SUP="$HOME/Library/Application Support/SteamPlay-Intel/live-trial"
test -f "$SUP/libsteamplay-intel-live.dylib"
/usr/bin/codesign --verify --strict "$SUP/libsteamplay-intel-live.dylib"
install -m 755 "$ROOT/scripts/intel-canonical-signing-trial.sh" "$SUP/Launch Signed Trial.command"
cat > "$SUP/Restore Steam.command" <<'EOF'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec "$PWD/Launch Signed Trial.command" --restore
EOF
chmod 755 "$SUP/Restore Steam.command"
echo "INTEL_SIGNED_LAUNCHER_PREPARED"
echo "No Steam file modified. Launch Signed Trial.command explicitly opts in to temporary executable replacement."
