#!/usr/bin/env python3
"""Export, Bereinigung und Prüfung der Home-Assistant-Konfiguration für dieses Repo.

Nur Python-Standardbibliothek. Liest /config ausschließlich lesend und schreibt
nur in das Zielverzeichnis (config/ und ui-export/ werden dort neu erzeugt).

  export  – Dateien + UI-Speicher (.storage) exportieren und bereinigen
  scan    – alles, was git committen würde, auf sensible Muster prüfen
            (Exit-Code 1 bei Funden -> update-repo.sh bricht ab)

Was ausgeschlossen bzw. ersetzt wird, steht in einer PRIVATEN JSON-Datei
außerhalb des Repos (Vorlage: tools/export.example.json).
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HEADER_UI = (
    "# Automatisch exportiert aus dem UI-Speicher von Home Assistant (.storage).\n"
    "# Nur zur Ansicht/Referenz – nicht direkt ladbar. Angelegt werden diese\n"
    "# Inhalte in HA über die Oberfläche.\n"
)
HELPER_DOMAINS = {
    "template", "utility_meter", "integration", "history_stats", "threshold",
    "min_max", "group", "derivative", "statistics", "trend", "filter",
    "tod", "switch_as_x", "random", "counter",
}
INPUT_DOMAINS = [
    "input_boolean", "input_number", "input_text", "input_datetime",
    "input_select", "input_button", "timer", "counter", "schedule",
]
DROP_KEYS = {"entry_id", "user_id", "device_id", "unique_id", "created_at",
             "modified_at", "discovery_keys", "subentries"}

# ---------------------------------------------------------------- YAML-Ausgabe
_RESERVED = {"y", "n", "yes", "no", "true", "false", "on", "off", "null", "~", ""}
_PLAIN = re.compile(r"^[A-Za-z_ÄÖÜäöüß][\w .\-/()%€+äöüÄÖÜß°·]*$")


def _scalar(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return json.dumps(v)
    s = str(v)
    if _PLAIN.fullmatch(s) and s.lower() not in _RESERVED and not s.endswith(" "):
        return s
    return json.dumps(s, ensure_ascii=False)  # JSON-String = gültiger YAML-Skalar


def _value(v, indent):
    """Liefert (Kopf, Folgezeilen) für einen Skalar; mehrzeilig als Blockliteral."""
    if isinstance(v, str) and "\n" in v and not v.endswith("\n") \
            and not v.startswith((" ", "\t")):
        pad = "  " * indent
        return "|-", [(pad + ln) if ln else "" for ln in v.split("\n")]
    return _scalar(v), []


def to_yaml(obj, indent=0):
    pad = "  " * indent
    out = []
    if isinstance(obj, dict):
        if not obj:
            return [pad + "{}"]
        for k, v in obj.items():
            key = _scalar(str(k))
            if isinstance(v, (dict, list)) and v:
                out.append(f"{pad}{key}:")
                out += to_yaml(v, indent + 1)
            elif isinstance(v, (dict, list)):
                out.append(f"{pad}{key}: {'{}' if isinstance(v, dict) else '[]'}")
            else:
                head, tail = _value(v, indent + 1)
                out.append(f"{pad}{key}: {head}")
                out += tail
    elif isinstance(obj, list):
        if not obj:
            return [pad + "[]"]
        for item in obj:
            if isinstance(item, (dict, list)) and item:
                sub = to_yaml(item, indent + 1)
                sub[0] = pad + "- " + sub[0].lstrip()
                out += sub
            elif isinstance(item, (dict, list)):
                out.append(f"{pad}- {'{}' if isinstance(item, dict) else '[]'}")
            else:
                head, tail = _value(item, indent + 1)
                out.append(f"{pad}- {head}")
                out += tail
    else:
        head, tail = _value(obj, indent)
        out.append(pad + head)
        out += tail
    return out


def dump_yaml(obj):
    return "\n".join(to_yaml(obj)) + "\n"


# ------------------------------------------------------------------- Hilfen
def strip_keys(obj):
    if isinstance(obj, dict):
        return {k: strip_keys(v) for k, v in obj.items() if k not in DROP_KEYS}
    if isinstance(obj, list):
        return [strip_keys(v) for v in obj]
    return obj


def load_storage(cfg_dir, key):
    p = cfg_dir / ".storage" / key
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8")).get("data")


def filter_top_level(text, exclude):
    """Entfernt Top-Level-Schlüssel (samt Unterbau) aus einer YAML-Datei, textbasiert,
    damit !include/!secret-Tags unverändert erhalten bleiben."""
    blocks, pending, cur = [], [], None
    for line in text.splitlines(keepends=True):
        m = re.match(r"^([A-Za-z_]\w*)\s*:", line)
        if m:
            cur = [m.group(1), pending + [line]]
            blocks.append(cur)
            pending = []
        elif line.startswith("#") or not line.strip():
            pending.append(line)
        elif cur is None:
            blocks.append([None, pending + [line]])
            pending = []
        else:
            cur[1] += pending + [line]
            pending = []
    if pending:
        blocks.append([None, pending])
    kept = "".join("".join(b[1]) for b in blocks if b[0] not in exclude)
    return re.sub(r"\n{3,}", "\n\n", kept)


def filter_list_items(text, exclude_ids):
    """Entfernt Einträge (Automationen) einer HA-Listendatei anhand ihrer id."""
    items, cur = [], []
    for line in text.splitlines(keepends=True):
        if line.startswith("- ") and cur:
            items.append(cur)
            cur = []
        cur.append(line)
    if cur:
        items.append(cur)
    kept = []
    for it in items:
        m = re.search(r"^(?:- |  )id:\s*['\"]?([^'\"\n]+)", "".join(it), re.M)
        if m and m.group(1).strip() in exclude_ids:
            continue
        kept.append("".join(it))
    return "".join(kept)


def apply_replacements(text, repl):
    for old, new in repl.items():
        text = text.replace(old, new)
    return text


# ------------------------------------------------------------------- Export
def cmd_export(priv, out):
    cfg = Path(priv.get("config_dir", "/config"))
    repl = priv.get("replace", {})
    for sub in ("config", "ui-export"):
        shutil.rmtree(out / sub, ignore_errors=True)
    (out / "config").mkdir(parents=True)
    written = []

    def write(rel, text):
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(apply_replacements(text, repl), encoding="utf-8")
        written.append(rel)

    # 1) YAML-Dateien (Whitelist)
    write("config/configuration.yaml", filter_top_level(
        (cfg / "configuration.yaml").read_text(encoding="utf-8"),
        set(priv.get("exclude_config_keys", []))))
    write("config/automations.yaml", filter_list_items(
        (cfg / "automations.yaml").read_text(encoding="utf-8"),
        set(priv.get("exclude_automation_ids", []))))
    for name in priv.get("include_yaml_files", []):
        src = cfg / name
        if src.is_file() and src.read_text(encoding="utf-8").strip():
            write(f"config/{name}", src.read_text(encoding="utf-8"))

    # 2) Dashboards aus .storage
    meta = {d.get("id"): d for d in (load_storage(cfg, "lovelace_dashboards") or {}).get("items", [])}
    for dash_id in priv.get("include_dashboards", []):
        data = load_storage(cfg, f"lovelace.{dash_id}")
        if not data or "config" not in data:
            print(f"WARNUNG: Dashboard {dash_id} nicht gefunden", file=sys.stderr)
            continue
        m = meta.get(dash_id, {})
        head = HEADER_UI + f"# Dashboard: {m.get('title', dash_id)} (url_path: {m.get('url_path', '?')})\n"
        write(f"ui-export/dashboards/{m.get('url_path', dash_id)}.yaml",
              head + dump_yaml(strip_keys(data["config"])))

    # 3) Helfer aus Config-Entries (Template, utility_meter, Riemann, ...)
    excl_titles = set(priv.get("exclude_helper_titles", []))
    by_domain = {}
    for e in (load_storage(cfg, "core.config_entries") or {}).get("entries", []):
        if e.get("domain") in HELPER_DOMAINS and e.get("title") not in excl_titles \
                and not e.get("disabled_by"):
            opts = dict(e.get("options") or {})
            opts.pop("name", None)
            by_domain.setdefault(e["domain"], []).append(
                {"name": e.get("title"), **strip_keys(opts)})
    for dom, items in sorted(by_domain.items()):
        items.sort(key=lambda x: str(x["name"]).lower())
        write(f"ui-export/helpers/{dom}.yaml", HEADER_UI + dump_yaml({dom: items}))

    # 4) Einfache Helfer (input_* usw.)
    for dom in INPUT_DOMAINS:
        data = load_storage(cfg, dom)
        items = [i for i in (data or {}).get("items", []) if i.get("name") not in excl_titles]
        if items:
            items.sort(key=lambda x: str(x.get("id")))
            write(f"ui-export/helpers/{dom}.yaml", HEADER_UI + dump_yaml({dom: strip_keys(items)}))

    print(f"Export fertig: {len(written)} Dateien")
    for w in written:
        print("  " + w)


# --------------------------------------------------------------------- Scan
RULES = [
    ("IPv4-Adresse", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
    ("IPv6-Adresse", re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){3,7}[0-9a-fA-F]{1,4}\b")),
    ("MAC/IEEE-Adresse", re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5,7}\b")),
    ("E-Mail", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("Tailscale/DynDNS/Cloud-Host", re.compile(
        r"[\w.-]*\.(?:ts\.net|duckdns\.org|nabu\.casa|ui\.nabu\.casa|ddns\.net|myfritz\.net)\b", re.I)),
    ("URL mit Host", re.compile(r"https?://(?!(?:www\.)?(?:home-assistant\.io|github\.com|"
                                r"hacs\.xyz|developers\.home-assistant\.io)\b)[^\s'\")]+", re.I)),
    ("Token/JWT", re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}")),
    ("GitHub-Token", re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[\w]{20,}")),
    ("Hex-ID (32+)", re.compile(r"\b[0-9a-f]{32,}\b")),
    ("ULID (Entry-ID)", re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")),
    ("Geheimnis-Schlüssel", re.compile(
        r"^\s*-?\s*(?:password|passwort|api_key|apikey|token|access_token|secret|client_secret)\s*:\s*(?!!secret)\S",
        re.I | re.M)),
    ("ID-Schlüssel", re.compile(r"^\s*-?\s*(?:device_id|user_id|entry_id|device_ieee|serial|serial_number)\s*:",
                                re.I | re.M)),
    ("Koordinate", re.compile(r"\b(?:latitude|longitude|lat|lon)\s*:|\b-?\d{1,3}\.\d{5,}\b", re.I)),
]
FORBIDDEN_NAMES = re.compile(
    r"(^|/)(secrets\.yaml|\.storage|home-assistant_v2\.db.*|.*\.log(\.\d+)?|.*\.tar|"
    r"\.cloud|\.ssh|.*\.pem|.*\.key|known_devices\.yaml|\.HA_VERSION)$")


def tracked_files(root):
    if (root / ".git").exists():
        res = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "--others",
                              "--exclude-standard"], capture_output=True, text=True, check=True)
        return [root / f for f in res.stdout.splitlines() if f]
    return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def mask(s):
    return s if len(s) <= 6 else s[:3] + "…" + s[-2:]


def cmd_scan(priv, target):
    deny = [w for w in priv.get("deny_words", []) if w]
    deny_re = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, deny)) + r")(?![A-Za-z0-9])",
                         re.I) if deny else None
    allow = set(priv.get("scan_allow", []))
    findings = []
    for p in sorted(tracked_files(target)):
        rel = p.relative_to(target).as_posix()
        if FORBIDDEN_NAMES.search(rel):
            findings.append((rel, 0, "VERBOTENE DATEI", rel))
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
                findings.append((rel, 0, "Binärdatei (nicht prüfbar)", rel))
            continue
        for no, line in enumerate(text.splitlines(), 1):
            rules = RULES + ([("Privates Stichwort", deny_re)] if deny_re else [])
            for name, rx in rules:
                for m in rx.finditer(line):
                    hit = m.group(0)
                    if hit in allow or line.strip() in allow:
                        continue
                    findings.append((rel, no, name, hit))
    if not findings:
        print("Scan sauber: keine Funde.")
        return 0
    print(f"FUNDLISTE ({len(findings)} Treffer) – nichts wird gepusht, bis das geklärt ist:\n")
    for rel, no, name, hit in findings:
        if name == "Privates Stichwort":
            hit = mask(hit)
        elif name == "Geheimnis-Schlüssel":
            hit = hit.split(":")[0] + ": ***"
        print(f"  {rel}:{no}  [{name}]  {hit}")
    print("\nAuflösen: in der privaten JSON unter 'replace' ersetzen, per 'exclude_*' ausschließen "
          "oder bewusst unter 'scan_allow' freigeben.")
    return 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["export", "scan"])
    ap.add_argument("--private", required=True, type=Path, help="private JSON-Konfiguration (nicht im Repo!)")
    ap.add_argument("--repo", required=True, type=Path, help="Repo-Verzeichnis")
    a = ap.parse_args()
    priv = json.loads(a.private.read_text(encoding="utf-8"))
    if a.private.resolve().is_relative_to(a.repo.resolve()):
        sys.exit("ABBRUCH: Die private Konfiguration liegt im Repo-Verzeichnis.")
    if a.command == "export":
        cmd_export(priv, a.repo)
        return 0
    return cmd_scan(priv, a.repo)


if __name__ == "__main__":
    sys.exit(main())
