"""Analyse retroactive : enrichit la memoire de Jarvis a partir des donnees deja disponibles.

Sources (toutes passent par le pipeline d'extraction normal : filtres, dedoublonnage, entites) :
  conversations  messages web/Telegram (chat_messages) + anciens episodes web/Telegram
  projects       projets locaux (~/Documents/projets) : README, manifeste, historique git
  github         depots GitHub (gh repo list) non presents en local
  calendar       evenements Apple Calendar (.ics) : recurrences et rendez-vous frequents
  music          gouts musicaux Libre.fm (12 mois + depuis toujours)

Usage :
  .venv/bin/python scripts/memory_backfill.py --dry-run
  .venv/bin/python scripts/memory_backfill.py --sources conversations,projects
Faire une sauvegarde de jarvis-data/jarvis.db avant un vrai passage.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALL_SOURCES = ("conversations", "projects", "github", "calendar", "music")
ACK = "Bien note."


def _turns_from_conversations(db_path: Path) -> list[tuple[str, str]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT role, content, created_at FROM chat_messages ORDER BY created_at, id"
    ).fetchall()
    turns: list[tuple[str, str]] = []
    pending_user: str | None = None
    for role, content, _ in rows:
        if role == "user":
            pending_user = content or ""
        elif role == "assistant" and pending_user is not None:
            turns.append((pending_user, content or ""))
            pending_user = None
    first_chat = rows[0][2] if rows else "9999"
    # Episodes anterieurs a chat_messages : resumes "Utilisateur: X -> Jarvis: Y".
    for (summary,) in conn.execute(
        "SELECT summary FROM episodes WHERE kind='conversation' AND channel IN ('web','telegram') "
        "AND ts < ? ORDER BY ts",
        (first_chat,),
    ):
        m = re.match(r"Utilisateur:\s*(.*?)\s*->\s*Jarvis:\s*(.*)", summary or "", re.DOTALL)
        if m:
            turns.append((m.group(1), m.group(2)))
    conn.close()
    return turns


def _git(path: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(path), *args], capture_output=True, text=True, timeout=20
        ).stdout.strip()
    except Exception:
        return ""


def _read_head(path: Path, limit: int) -> str:
    try:
        return path.read_text(errors="ignore")[:limit]
    except Exception:
        return ""


_CODE_EXT = {
    ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript",
    ".jsx": "JavaScript", ".rs": "Rust", ".go": "Go", ".astro": "Astro", ".vue": "Vue",
    ".svelte": "Svelte", ".java": "Java", ".kt": "Kotlin", ".swift": "Swift", ".c": "C",
    ".cpp": "C++", ".cs": "C#", ".php": "PHP", ".rb": "Ruby", ".sql": "SQL", ".gd": "GDScript",
}  # fmt: skip
_SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "dist", "build", "target", "__pycache__"}


def _languages(path: Path) -> str:
    counts: Counter[str] = Counter()
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        for f in files:
            lang = _CODE_EXT.get(Path(f).suffix.lower())
            if lang:
                counts[lang] += 1
    return ", ".join(f"{lang} ({n} fichiers)" for lang, n in counts.most_common(4))


def _project_text(path: Path) -> str:
    parts = [f"Voici un de mes projets perso, dans le dossier {path}."]
    remote = _git(path, "remote", "get-url", "origin")
    if remote:
        parts.append(f"Depot distant : {re.sub(r'https://[^@/]+@', 'https://', remote)}.")
    first = _git(path, "log", "--reverse", "--format=%ad", "--date=short").split("\n")[0]
    last = _git(path, "log", "-1", "--format=%ad", "--date=short")
    count = _git(path, "rev-list", "--count", "HEAD")
    if count:
        parts.append(f"Historique git : {count} commits, du {first} au {last}.")
    langs = _languages(path)
    if langs:
        parts.append(f"Langages : {langs}.")
    for manifest in ("package.json", "pyproject.toml", "Cargo.toml"):
        mp = path / manifest
        if not mp.exists():
            continue
        if manifest == "package.json":
            try:
                pkg = json.loads(mp.read_text())
                deps = sorted({*pkg.get("dependencies", {}), *pkg.get("devDependencies", {})})
                parts.append(
                    f"package.json : {pkg.get('name', '')} — {pkg.get('description', '')} ; "
                    f"dependances principales : {', '.join(deps[:25])}."
                )
            except Exception:
                pass
        else:
            parts.append(f"{manifest} (extrait) :\n{_read_head(mp, 800)}")
    for readme in ("README.md", "README.MD", "readme.md", "README"):
        rp = path / readme
        if rp.exists():
            parts.append(f"README (extrait) :\n{_read_head(rp, 2500)}")
            break
    return "\n".join(parts)


def _turns_from_projects(projects_dir: Path) -> list[tuple[str, str]]:
    turns = []
    for p in sorted(projects_dir.iterdir()):
        if p.is_dir() and not p.name.startswith("."):
            turns.append((_project_text(p), ACK))
    return turns


def _local_remotes(projects_dir: Path) -> set[str]:
    names = set()
    for p in projects_dir.iterdir():
        if p.is_dir():
            remote = _git(p, "remote", "get-url", "origin")
            if remote:
                names.add(remote.rstrip("/").removesuffix(".git").split("/")[-1].lower())
    return names


def _turns_from_github(projects_dir: Path) -> list[tuple[str, str]]:
    try:
        out = subprocess.run(
            ["gh", "repo", "list", "--limit", "200", "--json",
             "name,description,primaryLanguage,isPrivate,createdAt,pushedAt,isFork"],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout  # fmt: skip
        repos = json.loads(out)
    except Exception as exc:
        print(f"  github ignore : {exc}")
        return []
    local = _local_remotes(projects_dir)
    lines = []
    for r in repos:
        if r["name"].lower() in local or r.get("isFork"):
            continue
        lang = (r.get("primaryLanguage") or {}).get("name") or "?"
        lines.append(
            f"- {r['name']} ({lang}, {'prive' if r['isPrivate'] else 'public'}, cree le "
            f"{r['createdAt'][:10]}, dernier push {r['pushedAt'][:10]}) : {r.get('description') or ''}"
        )
    turns = []
    for i in range(0, len(lines), 8):
        chunk = "\n".join(lines[i : i + 8])
        turns.append((f"Voici d'autres depots GitHub qui m'appartiennent :\n{chunk}", ACK))
    return turns


def _parse_ics_all(ics_text: str) -> list[dict[str, str]]:
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    events, cur = [], None
    for line in unfolded.splitlines():
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            prop = key.split(";")[0].upper()
            if prop in ("SUMMARY", "DTSTART", "RRULE", "LOCATION"):
                cur[prop] = val.replace("\\,", ",").replace("\\;", ";")
    return events


async def _turns_from_calendar() -> list[tuple[str, str]]:
    import httpx

    url = os.environ.get("APPLE_CALENDAR_ICS_URL", "").strip()
    if not url:
        print("  calendar ignore : APPLE_CALENDAR_ICS_URL absent")
        return []
    url = "https://" + url[len("webcal://") :] if url.startswith("webcal://") else url
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    events = _parse_ics_all(resp.text)
    recurring = sorted(
        {f"{e.get('SUMMARY', '?')} ({e['RRULE']})" for e in events if e.get("RRULE")}
    )
    freq = Counter(e.get("SUMMARY", "?") for e in events if not e.get("RRULE"))
    places = Counter(e["LOCATION"] for e in events if e.get("LOCATION"))
    years = Counter(e.get("DTSTART", "")[:4] for e in events)
    text = (
        f"Voici un resume de mon calendrier Apple ({len(events)} evenements, annees : "
        f"{dict(years.most_common(6))}).\n"
        f"Evenements recurrents : {'; '.join(recurring[:40]) or 'aucun'}.\n"
        f"Rendez-vous les plus frequents : "
        f"{'; '.join(f'{s} (x{n})' for s, n in freq.most_common(40))}.\n"
        f"Lieux frequents : {'; '.join(f'{p} (x{n})' for p, n in places.most_common(15)) or 'aucun'}."
    )
    return [(text, ACK)]


async def _turns_from_music() -> list[tuple[str, str]]:
    from jarvis_core.integrations.lifestyle import LibreFmIntegration

    lf = LibreFmIntegration(enabled=True)
    if not lf.username:
        print("  music ignore : LIBREFM_USERNAME absent")
        return []
    turns = []
    for period in ("12month", "overall"):
        res = await lf.analyze_taste(period=period, limit=25)
        await asyncio.sleep(3)  # Libre.fm limite le debit
        if not res.get("ok") or not res["top_artists"]:
            continue
        artists = ", ".join(f"{a['name']} ({a['playcount']})" for a in res["top_artists"])
        tracks = ", ".join(f"{t['name']} - {t['artist']}" for t in res["top_tracks"][:15])
        turns.append(
            (
                f"Mes ecoutes Apple Music sur la periode {period} : artistes les plus ecoutes "
                f"(nombre d'ecoutes) : {artists}. Titres favoris : {tracks}.",
                ACK,
            )
        )
    return turns


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--sources", default=",".join(ALL_SOURCES))
    ap.add_argument("--data-dir", default=str(ROOT / "jarvis-data"))
    ap.add_argument("--projects-dir", default=str(Path.home() / "Documents" / "projets"))
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true", help="liste les echanges sans appeler le LLM")
    args = ap.parse_args()

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    data_dir, projects_dir = Path(args.data_dir), Path(args.projects_dir)

    batches: dict[str, list[tuple[str, str]]] = {}
    for src in sources:
        if src == "conversations":
            batches[src] = _turns_from_conversations(data_dir / "jarvis.db")
        elif src == "projects":
            batches[src] = _turns_from_projects(projects_dir)
        elif src == "github":
            batches[src] = _turns_from_github(projects_dir)
        elif src == "calendar":
            batches[src] = await _turns_from_calendar()
        elif src == "music":
            batches[src] = await _turns_from_music()
        else:
            print(f"source inconnue : {src}")
            return 2

    from jarvis_core.memory.engine import MemoryEngine

    for src, turns in batches.items():
        kept = [
            t
            for t in turns
            if "<untrusted" not in (t[0] + t[1]).lower()
            and (src != "conversations" or MemoryEngine.should_remember_turn(t[0], t[1]))
        ]
        batches[src] = kept
        print(f"{src} : {len(kept)} echanges retenus sur {len(turns)}")
    if args.dry_run:
        for src, turns in batches.items():
            for u, _ in turns[:2]:
                print(f"--- {src} ---\n{u[:600]}\n")
        return 0

    from jarvis_core.runtime import build_runtime

    rt = build_runtime(data_dir, ROOT / "config")
    engine, router = rt.memory_engine, rt.router
    sem = asyncio.Semaphore(max(1, args.concurrency))
    totals: Counter[str] = Counter()

    async def one(src: str, user: str, assistant: str) -> None:
        async with sem:
            # apply_extracted_facts_json est synchrone : pas d'entrelacement des ecritures.
            facts = await engine.extract_facts_from_turn_async(user, assistant, router)
            totals[src] += len(facts)

    for src, turns in batches.items():
        await asyncio.gather(*(one(src, u, a) for u, a in turns))
        print(f"{src} : {totals[src]} faits crees ou confirmes", flush=True)

    print("Jardinage (fusion d'entites, doublons, contradictions)...", flush=True)
    from jarvis_core.memory.gardener import MemoryGardener

    garden = await MemoryGardener(engine, max_entities=200).run(router)
    print(f"Jardinage : {garden}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
