"""Interface en ligne de commande d'JARVIS 2.0 (jarvis chat et jarvis eval)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from jarvis_core.resources import resolve_base_root, resolve_config_dir

ROOT_DIR = resolve_base_root()
for p in (
    ROOT_DIR,
    ROOT_DIR / "packages" / "shared",
    ROOT_DIR / "packages" / "core",
    ROOT_DIR / "packages" / "desktop",
):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


async def _run_eval_cmd(
    save: bool = False,
    scenario_id: str | None = None,
    compare: bool = False,
) -> int:
    from jarvis_shared.rest_models import EvalScenarioResult as ApiEvalResult
    from jarvis_shared.rest_models import EvalSuiteResult

    from evals.harness import EvalHarness, compare_eval_runs

    harness = EvalHarness()
    latest_path = ROOT_DIR / "evals" / "latest.json"
    previous: EvalSuiteResult | None = None
    if compare and latest_path.is_file():
        try:
            previous = EvalSuiteResult.model_validate_json(latest_path.read_text(encoding="utf-8"))
        except Exception:
            previous = None

    results = await harness.run_all(scenario_id=scenario_id)
    passed = sum(1 for r in results if r.passed)
    for r in results:
        status = "OK" if r.passed else "ECHEC"
        print(f"[{status}] {r.scenario_id} ({r.category}, {r.latency_ms:.1f}ms) : {r.details}")
    print(f"\nTotal : {passed}/{len(results)} scenarios valides.")

    if compare and previous is not None:
        current = EvalSuiteResult(
            run_at="",
            total=len(results),
            passed=passed,
            scenarios=[
                ApiEvalResult(
                    id=r.scenario_id,
                    title=r.scenario_id,
                    model="eval-harness",
                    passed=r.passed,
                    latency_ms=r.latency_ms,
                    score=1.0 if r.passed else 0.0,
                    retries=r.retries,
                )
                for r in results
            ],
        )
        diff = compare_eval_runs(current, previous)
        print(
            f"Comparaison : delta_passed={diff['passed_delta']:+d}, "
            f"regressions={diff['regressions']}, fixes={diff['fixed']}, "
            f"delta_latency={diff['latency_delta_ms']:+.1f}ms, "
            f"delta_retries={diff['retries_delta']:+d}"
        )

    if save:
        out = harness.save_report(results, latest_path)
        print(f"Rapport enregistré : {out}")
    return 0 if passed == len(results) else 1


async def _run_audit_cmd(args: argparse.Namespace) -> int:
    from jarvis_core.agent.periodic_audit import PeriodicAuditService, capture_human_edit
    from jarvis_core.memory.schema import MemoryDatabase

    data_dir = Path(os.environ.get("JARVIS_DATA_DIR", str(ROOT_DIR / "jarvis-data"))).expanduser()
    db = MemoryDatabase(data_dir / "jarvis.db")
    service = PeriodicAuditService(db=db, data_dir=data_dir)

    if args.audit_action == "run":
        props = service.run_cycle(window_days=int(args.days))
        if not props:
            print("Aucune proposition générée sur la période.")
            return 0
        for p in props:
            print(f"[{p.id}] ({p.risk}) {p.title}\n  Preuve : {p.evidence}")
        return 0
    if args.audit_action == "list":
        props = db.list_audit_proposals(status=args.status, limit=50)
        for p in props:
            print(f"[{p.id}] {p.status} ({p.risk}) {p.title}")
        return 0
    if args.audit_action == "decide":
        res = await service.decide_proposal(args.proposal_id, args.decision)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    if args.audit_action == "record-edit":
        before = Path(args.before).read_text(encoding="utf-8") if args.before else ""
        after = Path(args.after).read_text(encoding="utf-8") if args.after else ""
        rec = capture_human_edit(
            db,
            before_text=before,
            after_text=after,
            artifact_path=args.artifact or "",
            goal_id=args.goal_id,
            subtask_id=args.subtask_id,
            role_profile=args.role or "",
            note=args.note or "",
        )
        print(f"Retouche enregistrée : {rec.id}")
        return 0
    return 1


async def _run_chat_cmd(model: str) -> int:
    from jarvis_core.runtime import build_runtime

    data_dir = Path(os.environ.get("JARVIS_DATA_DIR", str(ROOT_DIR / "jarvis-data"))).expanduser()
    try:
        runtime = build_runtime(
            data_dir=data_dir, config_dir=resolve_config_dir(ROOT_DIR), allow_offline=False
        )
    except RuntimeError as exc:
        print(f"Erreur : {exc}")
        return 1

    if model:
        runtime.router.set_role_model("agent", model)
    active = runtime.router.get_role_route("agent")
    print(
        f"JARVIS CLI prêt (modèle={active.provider}:{active.model}). Tapez /model <slug> ou /quit."
    )

    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/quit", "/exit"):
            return 0
        if line.startswith("/model "):
            target = line.split(maxsplit=1)[1].strip()
            route = runtime.router.set_role_model("agent", target)
            print(f"Modèle actif : {route.provider}:{route.model}")
            continue
        emitted = False

        def _print_chunk(chunk: str) -> None:
            nonlocal emitted
            emitted = True
            print(chunk, end="", flush=True)

        res = await runtime.agent.run_turn(line, channel="cli", on_delta=_print_chunk)
        if not emitted and res.text:
            print(res.text, end="", flush=True)
        print()


def _get_db():
    from jarvis_core.memory.schema import MemoryDatabase

    data_dir = Path(os.environ.get("JARVIS_DATA_DIR", str(ROOT_DIR / "jarvis-data"))).expanduser()
    return MemoryDatabase(data_dir / "jarvis.db")


def _run_orders_cmd(args: argparse.Namespace) -> int:
    db = _get_db()
    action = args.action

    if action == "list":
        orders = db.list_orders(active_only=not args.all)
        if not orders:
            print("Aucun ordre enregistré.")
            return 0
        print(f"{'ID':<15} {'Actif':<8} {'Urgence':<8} {'Déclencheur':<30} {'Expiration':<20} Note")
        print("-" * 90)
        for o in orders:
            active_str = "Oui" if o.get("active") else "Non"
            trigger = o.get("text_match") or f"{o.get('source_glob')}:{o.get('event_type_glob')}"
            exp = o.get("expires_at") or "Indéterminée"
            print(
                f"{o.get('id'):<15} {active_str:<8} {o.get('min_urgency'):<8} {trigger[:28]:<30} {exp[:18]:<20} {o.get('note', '')}"
            )
        return 0

    if action == "add":
        from jarvis_shared.notifications import NotificationOrder

        order = NotificationOrder(
            text_match=args.text,
            min_urgency=args.urgency,
            expires_at=args.expires,
            max_fires=args.max_fires,
            note=args.note or (f"Surveiller: {args.text}" if args.text else ""),
        )
        db.upsert_order(order.model_dump())
        print(
            f"Ordre créé : #{order.id} (Urgence {order.min_urgency}, déclencheur: {args.text or '*'})"
        )
        return 0

    if action == "rm":
        ok = db.revoke_order(args.order_id)
        if ok:
            print(f"Ordre #{args.order_id} révoqué.")
            return 0
        print(f"Erreur : ordre #{args.order_id} introuvable.")
        return 1

    return 0


def _run_policy_cmd(args: argparse.Namespace) -> int:
    from jarvis_core.notifications.policy import PolicyStore

    db = _get_db()
    store = PolicyStore(db)

    if args.action == "show":
        p = store.get()
        print("=== Politique de notification Jarvis ===")
        print(f"- Statut global          : {'Actif' if p.enabled else 'Désactivé'}")
        print(
            f"- Heures calmes          : {p.quiet_start} à {p.quiet_end} (Urgence admise la nuit: niveau {p.quiet_allow_urgency})"
        )
        print(f"- Appels autorisés       : {'Oui' if p.allow_calls else 'Non'}")
        print(f"- Appels extrême urgence : {'Oui' if p.allow_emergency_calls else 'Non'}")
        print(f"- Plafond d'appels       : {p.max_calls_per_day} appels/jour")
        print(f"- Échelle de canaux      : {' -> '.join(p.channel_ladder)}")
        return 0

    if args.action == "set":
        updates = {}
        if args.no_calls:
            updates["allow_calls"] = False
        if args.allow_calls:
            updates["allow_calls"] = True
        if args.calls_only_emergency:
            updates["allow_calls"] = False
            updates["allow_emergency_calls"] = True
        if args.quiet_start:
            updates["quiet_start"] = args.quiet_start
        if args.quiet_end:
            updates["quiet_end"] = args.quiet_end
        if args.max_calls:
            updates["max_calls_per_day"] = args.max_calls

        p = store.update(**updates)
        print("Politique mise à jour avec succès :")
        print(
            f"Appels={p.allow_calls}, ExtrêmeUrgence={p.allow_emergency_calls}, Nuit={p.quiet_start}-{p.quiet_end}"
        )
        return 0

    return 0


async def _run_notify_test_cmd(args: argparse.Namespace) -> int:

    from jarvis_core.runtime import build_runtime

    data_dir = Path(os.environ.get("JARVIS_DATA_DIR", str(ROOT_DIR / "jarvis-data"))).expanduser()
    runtime = build_runtime(
        data_dir=data_dir, config_dir=resolve_config_dir(ROOT_DIR), allow_offline=True
    )
    msg = args.message or "Test de notification Jarvis"
    channel = args.channel
    sender = runtime.channels.get(channel)
    if not sender:
        print(f"Canal '{channel}' non configuré ou introuvable dans runtime.channels.")
        print(f"Canaux disponibles : {list(runtime.channels.keys())}")
        return 1
    res = await sender.send(msg, urgency=3)
    print(f"Résultat envoi [{channel}] : {res}")
    return 0


def _data_dir() -> Path:
    return Path(os.environ.get("JARVIS_DATA_DIR", str(ROOT_DIR / "jarvis-data"))).expanduser()


async def _run_memory_triage_cmd(args: argparse.Namespace) -> int:
    from jarvis_core.backup import backup_dir_for
    from jarvis_core.memory.triage import triage_memory
    from jarvis_core.runtime import build_runtime

    data_dir = _data_dir()
    runtime = build_runtime(
        data_dir=data_dir,
        config_dir=resolve_config_dir(ROOT_DIR),
        allow_offline=False,
    )
    stats = await triage_memory(
        runtime.memory_engine,
        runtime.router,
        backup_dir=backup_dir_for(data_dir),
        batch_size=int(args.batch_size),
    )
    print(
        f"Tri terminé : {stats['facts_before']} -> {stats['facts_after']} faits actifs "
        f"({stats['archived_bruit']} bruit, {stats['archived_errone']} errones, "
        f"{stats['upgraded_tres_prive']} tres_prive) ; "
        f"entites {stats['entities_before']} -> {stats['entities_after']} "
        f"({stats['orphans_pruned']} orphelines elaguees, {stats['merged_entities']} fusionnees)."
    )
    return 0


async def _run_memory_import_archive_cmd(args: argparse.Namespace) -> int:
    from jarvis_core.backup import backup_dir_for
    from jarvis_core.memory.archive_import import import_personal_archive
    from jarvis_core.runtime import build_runtime

    data_dir = _data_dir()
    runtime = build_runtime(
        data_dir=data_dir,
        config_dir=resolve_config_dir(ROOT_DIR),
        allow_offline=bool(args.no_llm or args.dry_run),
    )
    owner_names = [s.strip() for s in str(args.owner or "Tom").split(",") if s.strip()]
    stats = await import_personal_archive(
        runtime.memory_engine,
        None if args.no_llm else runtime.router,
        Path(args.path),
        source=args.source,
        owner_names=owner_names or ["Tom"],
        max_chunks=int(args.max_chunks),
        use_llm=not bool(args.no_llm),
        dry_run=bool(args.dry_run),
        backup_dir=None if args.dry_run else backup_dir_for(data_dir),
    )
    if stats.get("dry_run"):
        print(
            f"[dry-run] {stats['messages_loaded']} messages lus "
            f"({stats['owner_messages']} de toi, {stats['conversations']} conversations, "
            f"{stats['chunks_planned']} blocs prévus)."
        )
    else:
        print(
            f"Import terminé : {stats['messages_loaded']} messages lus, "
            f"{stats['style_samples']} echantillons de style, "
            f"{stats['facts_created']} faits créés, "
            f"{stats['entities']} entites, {stats['links']} liens."
        )
    return 0


async def _run_memory_migrate_cmd(args: argparse.Namespace) -> int:
    from jarvis_core.backup import backup_dir_for
    from jarvis_core.memory.migrate import migrate_memory
    from jarvis_core.runtime import build_runtime

    data_dir = _data_dir()
    runtime = build_runtime(
        data_dir=data_dir,
        config_dir=resolve_config_dir(ROOT_DIR),
        allow_offline=bool(args.no_llm),
    )
    stats = await migrate_memory(
        runtime.memory_engine,
        None if args.no_llm else runtime.router,
        backup_dir_for(data_dir),
        use_llm=not bool(args.no_llm),
    )
    print(
        f"Migration terminée : {stats['facts_attached']} faits rattaches, "
        f"{stats['entities']} entites, {stats['links']} liens, "
        f"{stats['pages_archived']} pages archivees."
    )
    return 0


def _run_backup_cmd(args: argparse.Namespace) -> int:
    from jarvis_core.backup import (
        BackupError,
        backup_database,
        backup_dir_for,
        backup_keep,
        list_backups,
        restore_database,
    )

    data_dir = _data_dir()
    directory = backup_dir_for(data_dir)
    db_path = data_dir / "jarvis.db"

    if args.action == "now":
        try:
            target = backup_database(db_path, directory)
        except BackupError as exc:
            print(f"Erreur : {exc}")
            return 1
        print(f"Sauvegarde créée : {target} ({target.stat().st_size / 1024:.1f} Ko)")
        return 0

    if args.action == "list":
        items = list_backups(directory)
        if not items:
            print(f"Aucune sauvegarde dans {directory}.")
            return 0
        print(f"{'Nom':<32} {'Taille':>10}  Créée le")
        for info in items:
            print(f"{info.path.name:<32} {info.size_bytes / 1024:>7.1f} Ko  {info.created_at}")
        print(f"\nConservees : {backup_keep()} (JARVIS_BACKUP_KEEP)")
        return 0

    if args.action == "restore":
        target = Path(args.file).expanduser()
        if not target.is_file():
            target = directory / args.file
        if not target.is_file():
            print(f"Erreur : sauvegarde introuvable ({args.file}).")
            return 1
        from jarvis_core.doctor import is_service_running

        if is_service_running() and not args.force:
            print(
                "Erreur : jarvis-core repond sur 127.0.0.1:8765. "
                "Arrête le service avant de restaurer (ou --force)."
            )
            return 1
        if not args.yes:
            answer = input(
                f"Restaurer {target.name} ? La base actuelle sera copiee de côté puis remplacee. [oui/N] "
            )
            if answer.strip().lower() not in ("oui", "o", "yes", "y"):
                print("Restauration annulée.")
                return 1
        try:
            safety = restore_database(target, db_path, directory)
        except BackupError as exc:
            print(f"Erreur : {exc}")
            return 1
        print(f"Base restauree depuis {target.name}.")
        if safety is not None:
            print(f"Ancienne base conservee : {safety}")
        print("Redémarre jarvis-core pour recharger la base.")
        return 0

    return 0


def _run_mission_earn_cmd(args: argparse.Namespace) -> int:
    import httpx

    api_url = str(args.api_url).rstrip("/")
    token = os.environ.get("JARVIS_API_TOKEN", "").strip()
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    tools: list[str] | None = None
    if args.tools:
        tools = [t.strip() for t in str(args.tools).split(",") if t.strip()]

    payload = {
        "max_spend_eur": float(args.max_spend_eur),
        "stop_loss_usd": float(args.stop_loss_usd) if args.stop_loss_usd is not None else None,
        "max_wall_days": int(args.max_wall_days) if args.max_wall_days is not None else None,
        "target_eur": float(args.target_eur),
        "tools": tools,
        "allow_shell": bool(getattr(args, "allow_shell", False)),
        "self_emails": list(getattr(args, "self_email", None) or []),
        "self_card_fingerprints": list(getattr(args, "self_card_fingerprint", None) or []),
        "require_payout": bool(getattr(args, "require_payout", False)),
    }
    try:
        resp = httpx.post(
            f"{api_url}/api/missions/earn",
            json=payload,
            headers=headers,
            timeout=20.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        print(f"Erreur lancement mission earn : {exc}")
        return 1

    scope = data.get("autonomy_scope") or {}
    oracle = data.get("revenue_oracle") or {}
    print(f"Mission earn lancée : {data.get('id')} ({data.get('status')})")
    print(
        f"  Cible : +{oracle.get('target_eur', 1.0):.2f} EUR "
        f"(baseline : {oracle.get('baseline_eur', 0.0):.2f} EUR)"
    )
    print(
        f"  Plafond dépense : {scope.get('max_spend_eur', 0.0):.2f} EUR | "
        f"Outils : {', '.join(scope.get('extra_auto_approve_tools') or [])}"
    )
    return 0


def _run_doctor_cmd(args: argparse.Namespace) -> int:
    import json

    from jarvis_core.doctor import collect_checks, format_report, worst_status

    checks = collect_checks(_data_dir(), ROOT_DIR, ROOT_DIR / ".env")
    status = worst_status(checks)
    if args.json:
        payload = {
            "status": status,
            "checks": [
                {"name": check.name, "status": check.status, "detail": check.detail}
                for check in checks
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_report(checks))
    return 0 if status != "fail" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="JARVIS 2.0 CLI (chat, eval, orders, policy, notify, backup, doctor)",
    )
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        load_dotenv(ROOT_DIR / ".env", override=False)
    sub = parser.add_subparsers(dest="command", required=True)

    eval_p = sub.add_parser("eval", help="Lance le banc d'essai reproductible (jarvis eval)")
    eval_p.add_argument(
        "--save", action="store_true", help="Enregistre le rapport dans evals/latest.json"
    )
    eval_p.add_argument(
        "--scenario",
        default=None,
        help="Identifiant d'un scénario unique à exécuter (ex: earn_one_euro_dry_run)",
    )
    eval_p.add_argument(
        "--compare",
        action="store_true",
        help="Compare les résultats au dernier evals/latest.json",
    )

    audit_p = sub.add_parser("audit", help="Audit périodique piloté par les retouches humaines")
    audit_sub = audit_p.add_subparsers(dest="audit_action", required=True)
    audit_run_p = audit_sub.add_parser("run", help="Lance un cycle d'audit (max 3 propositions)")
    audit_run_p.add_argument("--days", type=int, default=14, help="Fenêtre d'analyse en jours")
    audit_list_p = audit_sub.add_parser("list", help="Liste les propositions d'audit")
    audit_list_p.add_argument("--status", default=None, help="Filtrer par statut")
    audit_dec_p = audit_sub.add_parser("decide", help="Valide ou écarte une proposition")
    audit_dec_p.add_argument("proposal_id", help="Identifiant de la proposition")
    audit_dec_p.add_argument("decision", choices=("adopt", "skip", "later"))
    audit_edit_p = audit_sub.add_parser("record-edit", help="Enregistre une retouche humaine")
    audit_edit_p.add_argument("--before", required=True, help="Fichier avant retouche")
    audit_edit_p.add_argument("--after", required=True, help="Fichier après retouche")
    audit_edit_p.add_argument("--artifact", default="", help="Chemin du livrable")
    audit_edit_p.add_argument("--goal-id", default=None)
    audit_edit_p.add_argument("--subtask-id", default=None)
    audit_edit_p.add_argument("--role", default="")
    audit_edit_p.add_argument("--note", default="")

    chat_p = sub.add_parser("chat", help="Lance une session interactive ou un changement de modèle")
    chat_p.add_argument(
        "--model", default="deepseek/deepseek-v4.1-flash-1017", help="Modèle ou alias initial"
    )

    # Orders
    orders_p = sub.add_parser("orders", help="Gère les ordres de notification persistés")
    orders_sub = orders_p.add_subparsers(dest="action", required=True)
    list_p = orders_sub.add_parser("list", help="Liste les ordres")
    list_p.add_argument("--all", action="store_true", help="Inclure les ordres révoqués ou expirés")
    add_p = orders_sub.add_parser("add", help="Ajoute un ordre")
    add_p.add_argument("--text", required=True, help="Texte ou mot-clé à surveiller")
    add_p.add_argument("--urgency", type=int, default=2, help="Niveau d'urgence minimum (0-4)")
    add_p.add_argument("--expires", default=None, help="Date ISO 8601 d'expiration")
    add_p.add_argument(
        "--max-fires", type=int, default=None, help="Nombre maximal de déclenchements"
    )
    add_p.add_argument("--note", default="", help="Note descriptive")
    rm_p = orders_sub.add_parser("rm", help="Révoque un ordre")
    rm_p.add_argument("order_id", help="Identifiant de l'ordre à révoquer")

    # Policy
    policy_p = sub.add_parser("policy", help="Affiche ou modifie la politique de notification")
    policy_sub = policy_p.add_subparsers(dest="action", required=True)
    policy_sub.add_parser("show", help="Affiche la politique actuelle")
    set_p = policy_sub.add_parser("set", help="Modifie la politique")
    set_p.add_argument("--no-calls", action="store_true", help="Désactive les appels vocaux")
    set_p.add_argument("--allow-calls", action="store_true", help="Active les appels vocaux")
    set_p.add_argument(
        "--calls-only-emergency",
        action="store_true",
        help="Autorise uniquement les appels de niveau 4",
    )
    set_p.add_argument("--quiet-start", help="Début des heures calmes (ex. 22:00)")
    set_p.add_argument("--quiet-end", help="Fin des heures calmes (ex. 08:00)")
    set_p.add_argument("--max-calls", type=int, help="Plafond quotidien d'appels")

    # Notify test
    notify_p = sub.add_parser("notify", help="Tests directs des canaux de notification")
    notify_sub = notify_p.add_subparsers(dest="action", required=True)
    test_p = notify_sub.add_parser("test", help="Teste l'envoi sur un canal")
    test_p.add_argument("--channel", default="telegram", help="Canal à tester (telegram)")
    test_p.add_argument("--message", default="Test de notification Jarvis", help="Message du test")

    # Memoire
    memory_p = sub.add_parser("memory", help="Outils de gestion de la mémoire")
    memory_sub = memory_p.add_subparsers(dest="memory_action", required=True)
    mem_migrate_p = memory_sub.add_parser(
        "migrate", help="Migre les faits et pages wiki vers le cerveau d'entites"
    )
    mem_migrate_p.add_argument(
        "--no-llm",
        action="store_true",
        help="Saute la classification et le jardinier LLM",
    )
    mem_import_p = memory_sub.add_parser(
        "import-archive",
        help="Analyse une archive personnelle (Instagram, WhatsApp, iMessage, ChatGPT, Claude, notes)",
    )
    mem_import_p.add_argument("path", help="Chemin du fichier, dossier ou .zip exporte")
    mem_import_p.add_argument(
        "--source",
        choices=["auto", "instagram", "whatsapp", "imessage", "chatgpt", "claude", "notes"],
        default="auto",
        help="Type d'archive (auto par defaut)",
    )
    mem_import_p.add_argument(
        "--owner",
        default="Tom",
        help="Ton ou tes noms d'expediteur separes par virgule (ex: 'Tom,Tom Dupont')",
    )
    mem_import_p.add_argument(
        "--max-chunks",
        type=int,
        default=40,
        help="Nombre max de blocs analysés par le modèle",
    )
    mem_import_p.add_argument(
        "--no-llm",
        action="store_true",
        help="Analyse locale deterministe sans appel LLM (style + contacts frequents)",
    )
    mem_import_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Affiche seulement les stats sans rien ecrire",
    )
    mem_triage_p = memory_sub.add_parser(
        "triage",
        help="Trie les faits actifs (bruit, errones, tres_prive), elague les orphelins et regenere Obsidian",
    )
    mem_triage_p.add_argument(
        "--batch-size",
        type=int,
        default=40,
        help="Nombre de faits par lot LLM",
    )

    # Backups
    backup_p = sub.add_parser("backup", help="Sauvegarde et restaure la base mémoire")
    backup_sub = backup_p.add_subparsers(dest="action", required=True)
    backup_sub.add_parser("now", help="Crée une sauvegarde immediatement")
    backup_sub.add_parser("list", help="Liste les sauvegardes existantes")
    restore_p = backup_sub.add_parser(
        "restore", help="Restaure une sauvegarde (service jarvis-core arrêté)"
    )
    restore_p.add_argument("file", help="Nom ou chemin de la sauvegarde")
    restore_p.add_argument("--yes", action="store_true", help="Ne pas demander confirmation")
    restore_p.add_argument(
        "--force",
        action="store_true",
        help="Restaurer même si jarvis-core repond encore (déconseillé)",
    )

    # Diagnostic
    doctor_p = sub.add_parser("doctor", help="Diagnostic de l'environnement et des données")
    doctor_p.add_argument("--json", action="store_true", help="Sortie JSON")

    # Missions autonomes (cote humain uniquement)
    mission_p = sub.add_parser("mission", help="Lance des missions autonomes préconfigurées")
    mission_sub = mission_p.add_subparsers(dest="mission_action", required=True)
    earn_p = mission_sub.add_parser("earn", help="Lance la mission 'gagne 1 EUR'")
    earn_p.add_argument(
        "--max-spend-eur", type=float, default=0.0, help="Plafond de dépense en EUR"
    )
    earn_p.add_argument(
        "--stop-loss-usd", type=float, default=15.0, help="Stop-loss LLM cumulé en USD"
    )
    earn_p.add_argument(
        "--max-wall-days", type=int, default=7, help="Durée maximale en jours calendaires"
    )
    earn_p.add_argument("--target-eur", type=float, default=1.0, help="Gain cible en EUR")
    earn_p.add_argument(
        "--tools",
        default=None,
        help="Liste d'outils auto-approuves separes par virgule",
    )
    earn_p.add_argument(
        "--allow-shell",
        action="store_true",
        help="Autorise write_file/run_command en mode auto-approuvé (exige JARVIS_SANDBOXED=1)",
    )
    earn_p.add_argument(
        "--self-email",
        action="append",
        default=[],
        help="Email personnel a exclure des encaissements (repeter si plusieurs)",
    )
    earn_p.add_argument(
        "--self-card-fingerprint",
        action="append",
        default=[],
        help="Empreinte de carte personnelle Stripe a exclure",
    )
    earn_p.add_argument(
        "--require-payout",
        action="store_true",
        help="Exige un payout bancaire paye (pas seulement un encaissement Stripe)",
    )
    earn_p.add_argument(
        "--api-url",
        default=os.environ.get("JARVIS_API_URL", "http://127.0.0.1:8765"),
        help="URL de l'API jarvis-core",
    )

    init_sb_p = mission_sub.add_parser(
        "init-sandbox", help="Initialise le jeton client, .env.mission et ./secrets/"
    )
    init_sb_p.add_argument("--env-file", default=None, help="Chemin du fichier .env.mission")
    init_sb_p.add_argument("--token-path", default=None, help="Chemin du jeton client hote")
    init_sb_p.add_argument(
        "--skip-docker-check", action="store_true", help="Ignore la vérification Docker"
    )

    preflight_p = mission_sub.add_parser(
        "preflight", help="Exécute le smoke test Docker reel sur docker-compose.mission.yml"
    )
    preflight_p.add_argument(
        "--compose-file", default=None, help="Fichier docker-compose.mission.yml"
    )
    preflight_p.add_argument("--env-file", default=None, help="Chemin du fichier .env.mission")
    preflight_p.add_argument("--token-path", default=None, help="Chemin du jeton client hote")
    preflight_p.add_argument(
        "--api-url",
        default=os.environ.get("JARVIS_API_URL", "http://127.0.0.1:8765"),
        help="URL de l'API jarvis-core",
    )
    preflight_p.add_argument(
        "--teardown",
        action="store_true",
        help="Arrête la stack Docker compose après la fin du preflight",
    )

    launch_p = mission_sub.add_parser(
        "launch", help="Exécute preflight puis lance une mission earn isolée"
    )
    launch_p.add_argument("--strategy-file", default=None, help="Fichier de strategie a injecter")
    launch_p.add_argument("--instructions", default=None, help="Instructions de strategie inline")
    launch_p.add_argument(
        "--max-spend-eur", type=float, default=0.0, help="Plafond de dépense en EUR"
    )
    launch_p.add_argument(
        "--stop-loss-usd", type=float, default=5.0, help="Stop-loss LLM cumule en USD"
    )
    launch_p.add_argument("--target-eur", type=float, default=1.0, help="Gain cible en EUR")
    launch_p.add_argument(
        "--max-wall-days", type=int, default=7, help="Durée maximale en jours calendaires"
    )
    launch_p.add_argument(
        "--self-email",
        action="append",
        default=[],
        help="Email personnel a exclure des encaissements",
    )
    launch_p.add_argument(
        "--no-allow-shell",
        action="store_true",
        help="Désactivé write_file/run_command en mode auto-approuvé",
    )
    launch_p.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Saute la vérification preflight avant le lancement",
    )
    launch_p.add_argument("--compose-file", default=None, help="Fichier docker-compose")
    launch_p.add_argument("--env-file", default=None, help="Fichier .env.mission")
    launch_p.add_argument("--token-path", default=None, help="Chemin du jeton client hote")
    launch_p.add_argument(
        "--api-url",
        default=os.environ.get("JARVIS_API_URL", "http://127.0.0.1:8765"),
        help="URL de l'API jarvis-core",
    )

    args = parser.parse_args(argv)
    if args.command == "eval":
        return asyncio.run(
            _run_eval_cmd(
                save=bool(args.save),
                scenario_id=args.scenario,
                compare=bool(args.compare),
            )
        )
    if args.command == "audit":
        return asyncio.run(_run_audit_cmd(args))
    if args.command == "chat":
        return asyncio.run(_run_chat_cmd(model=str(args.model)))
    if args.command == "orders":
        return _run_orders_cmd(args)
    if args.command == "policy":
        return _run_policy_cmd(args)
    if args.command == "notify" and args.action == "test":
        return asyncio.run(_run_notify_test_cmd(args))
    if args.command == "memory" and args.memory_action == "migrate":
        return asyncio.run(_run_memory_migrate_cmd(args))
    if args.command == "memory" and args.memory_action == "import-archive":
        return asyncio.run(_run_memory_import_archive_cmd(args))
    if args.command == "memory" and args.memory_action == "triage":
        return asyncio.run(_run_memory_triage_cmd(args))
    if args.command == "backup":
        return _run_backup_cmd(args)
    if args.command == "doctor":
        return _run_doctor_cmd(args)
    if args.command == "mission" and args.mission_action == "earn":
        return _run_mission_earn_cmd(args)
    if args.command == "mission" and args.mission_action == "init-sandbox":
        from jarvis_core.mission_cli import DEFAULT_CLIENT_TOKEN_PATH, run_init_sandbox

        return run_init_sandbox(
            token_path=Path(args.token_path) if args.token_path else DEFAULT_CLIENT_TOKEN_PATH,
            env_file=Path(args.env_file) if args.env_file else None,
            skip_docker_check=bool(args.skip_docker_check),
        )
    if args.command == "mission" and args.mission_action == "preflight":
        from jarvis_core.mission_cli import DEFAULT_CLIENT_TOKEN_PATH, run_preflight

        report = run_preflight(
            compose_file=Path(args.compose_file) if args.compose_file else None,
            env_file=Path(args.env_file) if args.env_file else None,
            token_path=Path(args.token_path) if args.token_path else DEFAULT_CLIENT_TOKEN_PATH,
            api_url=str(args.api_url),
            teardown=bool(args.teardown),
        )
        return 0 if report.passed else 1
    if args.command == "mission" and args.mission_action == "launch":
        from jarvis_core.mission_cli import DEFAULT_CLIENT_TOKEN_PATH, run_launch

        return run_launch(
            strategy_file=Path(args.strategy_file) if args.strategy_file else None,
            instructions=args.instructions,
            max_spend_eur=float(args.max_spend_eur),
            stop_loss_usd=float(args.stop_loss_usd),
            target_eur=float(args.target_eur),
            max_wall_days=int(args.max_wall_days),
            self_emails=list(args.self_email or []),
            allow_shell=not bool(args.no_allow_shell),
            skip_preflight=bool(args.skip_preflight),
            compose_file=Path(args.compose_file) if args.compose_file else None,
            env_file=Path(args.env_file) if args.env_file else None,
            token_path=Path(args.token_path) if args.token_path else DEFAULT_CLIENT_TOKEN_PATH,
            api_url=str(args.api_url),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
