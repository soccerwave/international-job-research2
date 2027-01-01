# Local EURAXESS inbox — stage 8 controlled release

Stage 7 isolated real-data replay passed (Actions run 50796132565).
Stage 8 prepares a release candidate. It does NOT certify production operation.

- Production workflow may execute only on main.
- Normal dispatch remains inbox-disabled, including external daily dispatch.
- The one-run boolean `local_inbox_canary` must be explicitly true, with all job limits uncapped and no recovery, bootstrap, or strict acceptance.
- Canary reads EURAXESS objects only. It never writes to the inbox.
- State and batch acknowledgement are one CAS transaction. Repeat delivery and offline reading are regression tested.
- Do not use the historical `LOCAL_INBOX_ENABLED` variable to activate production; it is deliberately not consulted.
- If credentials are missing or invalid at construction, the canary stops before mutation. If inbox reading fails later, cloud processing continues and diagnostics record ERROR, without ledger acknowledgement.
- No production merge or dispatch until the release-gate evidence is reviewed and approved.

After release-gate acceptance: merge the reviewed branch while inbox remains off, run one explicitly approved main-only canary, inspect generation, ledger, source diagnostics, Rule/Luna output and Telegram publication. Do not treat workflow success alone as proof of inbox ingestion. The next normal dispatch has inbox off; a sustained rollout requires another explicit decision.
