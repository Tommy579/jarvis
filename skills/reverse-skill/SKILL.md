---
name: reverse-skill
description: >-
  Reverse engineering, APK/Android/iOS/macOS mobile analysis, binary analysis
  (ELF/PE/.NET/Go/Rust, IDA Pro, Ghidra, Binary Ninja, radare2), frontend JS &
  browser-extension reverse engineering, protocol/PCAP analysis,
  firmware/hardware security, digital forensics, code audit, CTF challenges, and
  authorized penetration testing / security research via the reverse-skill
  router pack.
---

# Reverse Skill Router (`~/.agents/reverse-skill`)

This skill wraps the canonical `reverse-skill` repository installed at `/home/tom/.agents/reverse-skill`.
It provides structured routing across 43 specialist security/reverse-engineering modules (`skills/*/SKILL.md`) and 42 CTF orchestrator modules (`CTF-Sandbox-Orchestrator/*/SKILL.md`), along with local tool discovery and case-scoping scripts.

## 1. Authorization & Scope Gate (Mandatory)

Follow `/home/tom/.agents/reverse-skill/RULES.md` strictly:
- **Read-only inspection vs. execution**: Reading repository files or `SKILL.md` modules is not authorization to execute target actions or install tools.
- **Explicit user approval**: Obtain explicit user approval before running side-effecting scripts or installing missing tools via `bootstrap-reverse.sh`.
- **Scope hard gate**: Never perform target actions until `work/<case>/scope.md` has `auth.status=granted` with a valid `network_profile` (or an explicitly authorized `offline-sample` scope). `--force` / `-Force` must never bypass scope controls.

## 2. Master Routing Hot Path (Linux)

1. **Read rules & master control**:
   - `/home/tom/.agents/reverse-skill/RULES.md`
   - `/home/tom/.agents/reverse-skill/skills/SKILL.md`
2. **Route the task to a `PRIMARY` module** (SSoT: `skills/config/routing.json`):
   ```bash
   bash /home/tom/.agents/reverse-skill/skills/scripts/master-route.sh --hint "<task>"
   ```
   If routing is ambiguous, consult `/home/tom/.agents/reverse-skill/skills/MASTER-ROUTING.md` and `/home/tom/.agents/reverse-skill/skills/routing.md`.
3. **Initialize and guard the case scope** before any target action:
   ```bash
   bash /home/tom/.agents/reverse-skill/skills/scripts/case-init.sh --hint "<task>" --case-name <case> --preset offline-sample --sample <path>
   bash /home/tom/.agents/reverse-skill/skills/scripts/case-guard.sh --case-root work/<case>
   ```
4. **Open and execute the routed specialist skill**:
   - Read `/home/tom/.agents/reverse-skill/skills/<PRIMARY>/SKILL.md` and follow its `ACTION REQUIRED` workflow.
   - When routed to `ctf-sandbox`, also use `/home/tom/.agents/reverse-skill/CTF-Sandbox-Orchestrator/`.
5. **Check local tool availability**:
   - Consult `/home/tom/.agents/reverse-skill/skills/tool-index.md` (or `.json`) before invoking or installing tools.
   - Refresh detection-only index when needed:
     ```bash
     bash /home/tom/.agents/reverse-skill/skills/scripts/refresh-tool-index.sh
     ```
   - Only install missing tools via `bash /home/tom/.agents/reverse-skill/skills/scripts/bootstrap-reverse.sh` after explicit user approval.

## 3. Included Specialist Modules (`/home/tom/.agents/reverse-skill/skills/`)

- **Binary & Reverse Engineering**: `reverse-engineering`, `ida-reverse`, `ghidra-reverse`, `binary-ninja-reverse`, `radare2`, `dotnet-reverse`, `go-rust-reverse`, `binary-diff`, `patch-diff-exploit`, `pwn-chain`, `edr-bypass-re`
- **Mobile, Desktop & Mac**: `apk-reverse`, `macos-reverse`, `thick-client`
- **Web, JS, Browser & Protocols**: `js-reverse`, `browser-automation`, `browser-extension-reverse`, `protocol-reverse`
- **Pentest, Cloud, AD & Code Audit**: `attack-chain`, `pentest-tools`, `api-security`, `cloud-k8s`, `windows-ad`, `identity-federation`, `database-security`, `code-audit`, `llm-security`
- **Forensics, Threat Intel, Firmware & Hardware**: `digital-forensics`, `threat-intelligence`, `threat-hunting`, `firmware-pentest`, `hardware-security`, `ot-ics`, `wifi-wireless`, `radio-sdr`, `email-security`
- **CTF & Reporting**: `ctf-sandbox` (+ `CTF-Sandbox-Orchestrator/`), `docs-generator`, `diagram-generator`, `case-review`, `field-journal`, `ops`
