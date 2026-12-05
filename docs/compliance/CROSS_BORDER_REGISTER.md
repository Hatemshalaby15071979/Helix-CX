# Cross-border and vendor register

> **Self-prepared, not legal advice, not reviewed by a lawyer.**

**Version:** 0.1 (2026-12-05)

## What leaves the host today: nothing

The default deployment is a single machine. Verified defaults:

| Channel | Default | Evidence |
|---|---|---|
| Speech-to-text | local provider (`disabled` until configured) | `voice_sessions.stt_provider` default `disabled` |
| Text-to-speech | local provider (`disabled` until configured) | `voice_sessions.tts_provider` default `disabled` |
| Chat model | configured provider; local Ollama in the measured runs | `docs/closure/evidence.md` R10-F |
| Embeddings | local `nomic-embed-text` in the measured runs | same |
| Analytics / telemetry | none configured by the repository | no exporter in the default environment |
| Backups | local disk path only | R12-F |

**Conclusion for Tier 0 and Tier 1: no transfer outside the host is configured.**
That is a statement about configuration, not a guarantee: an operator can set a
provider URL, and the next table is where that must be recorded.

## Vendors — must be completed before any external provider is enabled

| Vendor | Service | Data sent | Region | Retention at vendor | Contract in place | Transfer basis |
|---|---|---|---|---|---|---|
| `[NONE]` | | | | | | |

Rules:

1. No row, no use. Enabling an external provider without a row here is a
   configuration defect.
2. Record `VOICE_DATA_REGION` and `VOICE_PROVIDER_RETENTION_POLICY` in the
   environment at the same time.
3. Matrix row 19 (`Bind processors by contract`) is `MISSING`: there is no
   contract template. Until there is one, an external provider cannot be used
   for Tier 2.
4. Update `PRIVACY_NOTICE.en.md` and `PRIVACY_NOTICE.ar.md` in the same commit.

## How to check what the host is talking to

```bash
# outbound connections owned by the backend process
ss -tpn | grep -i python || true
# firewall rules (R12-F installs these)
sudo ufw status verbose
```

Any unexpected outbound connection to a cloud endpoint is an incident
(`BREACH_RUNBOOK.md` §2).

## Known historical observation

During the R10-F voice work, a stale `CLOSE-WAIT` socket to an analytics endpoint
was observed on a third-party desktop application, not on the Helix-CX backend.
It is recorded in `docs/closure/evidence.md` as a locality caveat, and it is one
reason the register exists: a claim of locality must be checked, not assumed.
