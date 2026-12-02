# Changelog

## 1.2.0-beta.14 — Orchestrator

- Restore the automatic Orchestrator Kit integration lost in beta.13, preserving existing user configuration.
- Document optional Context7 and OpenCode V2 Superpowers installation.

## 1.2.0-beta.13 — Instalação unificada

- Instala automaticamente o Axurion OpenCode junto com o Gateway CLI e preserva o OpenCode oficial.
- Descobre o fork instalado mesmo antes de atualizar o PATH e pede confirmação antes de usar o OpenCode oficial.
- Mantém o modo offline sem downloads e esclarece a recuperação em caso de falha.
- Simplifica os comandos de instalação para macOS, Linux, PowerShell e CMD.

## 1.2.0-beta.12 — Instalador Windows

- Corrige a verificação de Python no Windows PowerShell e oferece instalação via winget com confirmação quando necessário.
- Documenta um comando de instalação de uma linha para Windows.

## 1.2.0-beta.11 — Session & Configuration Management

- Add native session resume shortcuts and persistent model and effort defaults.
- Preserve the installed Python runtime across updates and repair managed launchers during bootstrap.
- Document harness-specific session and configuration limitations.

## 1.2.0-beta.7 — Axurion OpenCode

- Prefer the Axurion OpenCode distribution with fallback to the original and report the selected version in doctor.
- Install or update the distribution from verified fork release assets.
- Fix the version message after a remote CLI update.

## 1.2.0-beta.5 — Session approval controls

- Add an opt-in `--yolo` flag for session-scoped native approval bypass in supported harnesses, with warnings.
- Reject the flag for Pi, where an equivalent has not been verified.

## 1.2.0-beta.4 — Updates and OpenCode configuration

- Add release update checks, verified downloads, channel selection and rollback.
- Configure OpenCode model and reasoning effort through its process environment, and add the max effort option.

## 1.2.0-beta.3 — OpenCode launch fix

- Remove the unsupported `mini` subcommand when launching OpenCode.

## 1.2.0-beta.2 — OpenCode JSONC compatibility

- Support existing OpenCode JSONC configurations while preserving unrelated settings and comments.
- Protect against conflicting providers, invalid configurations and interrupted updates.
- Keep other harness integrations and session affinity experimental; see the compatibility matrix.

## 1.2.0-beta.1 — Multi-Harness Support

- Added a configurable default harness and native provider configuration for OpenCode and Pi, plus isolated Claude Code launch and the existing Codex profile.
- Added model synchronization, harness discovery, integration installation/removal and local diagnostics. Provider updates preserve unrelated JSON settings, back up changes and refuse conflicting edits.
- Added child-process credential injection and tests using gateway fixtures. No inference is performed by setup, synchronization or diagnostics.
- OpenCode v2 provider loading and reasoning payloads were validated with a local simulated gateway; real router behavior remains unverified; Pi thinking is disabled pending mapping validation. Claude requires an Anthropic-compatible gateway and Claude model ID. See `docs/multi-harness.md` for limitations.

## 1.1.0

- Existing gateway CLI and independent Codex integration.
