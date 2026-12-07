#!/usr/bin/env bash
# Aktualisiert das öffentliche Repo aus der laufenden HA-Konfiguration.
# Ablauf: Export -> Bereinigung -> Scan (harte Sperre) -> Diff anzeigen -> Rückfrage -> Push.
# Es wird NIE ohne ausdrückliches "j" gepusht.
#
# Aufruf in der Terminal-&-SSH-App:  bash /share/home-assistant-config/tools/update-repo.sh
set -euo pipefail

REPO="${REPO:-/share/home-assistant-config}"
PRIVATE="${PRIVATE:-/config/.repo_private/export.json}"
KEY="${KEY:-/config/.repo_private/deploy_key}"
KNOWN="${KNOWN:-/config/.repo_private/known_hosts}"
PY="$REPO/tools/ha_export.py"

command -v git >/dev/null || { echo "FEHLT: git"; exit 1; }
command -v python3 >/dev/null || {
  echo "FEHLT: python3 – in der Terminal-&-SSH-App unter Konfiguration -> apks 'python3' eintragen, App neu starten."
  exit 1; }
[[ -f "$PRIVATE" ]] || { echo "FEHLT: private Konfiguration $PRIVATE"; exit 1; }
[[ -f "$KEY" ]]     || { echo "FEHLT: Deploy-Key $KEY"; exit 1; }
[[ -f "$KNOWN" ]]   || { echo "FEHLT: $KNOWN (github.com-Hostschlüssel)"; exit 1; }

cd "$REPO"
email="$(git config user.email || true)"
if [[ ! "$email" =~ @users\.noreply\.github\.com$ ]]; then
  echo "ABBRUCH: Commit-Adresse '$email' ist keine GitHub-noreply-Adresse."
  echo "         git config user.email <ID>+<name>@users.noreply.github.com"
  exit 1
fi
export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o UserKnownHostsFile=$KNOWN -o StrictHostKeyChecking=yes"

if git rev-parse --abbrev-ref '@{u}' >/dev/null 2>&1; then
  echo "== Stand von GitHub holen"
  git pull --ff-only
fi

echo "== Export"
python3 "$PY" export --private "$PRIVATE" --repo "$REPO"

echo "== Scan"
if ! python3 "$PY" scan --private "$PRIVATE" --repo "$REPO"; then
  echo
  echo "ABBRUCH: Fundliste klären, dann erneut starten. Es wurde nichts committet."
  exit 2
fi

git add -A
if git diff --cached --quiet; then
  echo "Keine Änderungen – nichts zu tun."
  exit 0
fi

echo "== Änderungen"
git status --short
echo
git diff --cached --stat
echo
read -r -p "Details ansehen? [j/N] " show
[[ "$show" == "j" ]] && git --no-pager diff --cached

read -r -p "Commit und Push nach GitHub? [j/N] " ok
if [[ "$ok" != "j" ]]; then
  git reset -q
  echo "Nichts gepusht."
  exit 0
fi

read -r -p "Commit-Nachricht [Konfiguration aktualisiert]: " msg
git commit -q -m "${msg:-Konfiguration aktualisiert} ($(date +%F))"
git push -u origin HEAD
echo "Fertig."
