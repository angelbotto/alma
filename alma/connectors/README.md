# Connectors

A connector lets agents use an outside account **without holding its long-lived secret**. The pattern:

1. **Connect** (`agregar`): the person authorizes once. The long-lived secret (refresh token, app token)
   goes to the vault (`$ALMA_HOME/_cuentas`), encrypted with the vault key. Nothing else stores it.
2. **Permit** (`alma <agent> can <connector>:<id> …`): alma.json says which agent may use which account and
   how (`servicios`, `solo_leer`, `enviar`). No permission, no pass.
3. **Pass** (`pase`): when an engine starts, alma — outside the sandbox — mints a short-lived credential for
   exactly that permission and writes it to `_cuentas/pases/<agent>-<engine>/<connector>-<id>.json` (0600,
   outside the agent's folder so a sandboxed engine can read but not rewrite it). `cuentas.preparar`
   renews it before `expira`.
4. **Wrapper** (`bin/pase/<cli>`): the agent calls the usual CLI; the wrapper picks the pass, adds the limits
   and runs the real CLI. It refuses flags that would change the token, home or limits.
5. **Rules**: `alma/rules.py` blocks agents from the vault, tokens and account management; `solo-claude`
   rules keep matching accounts off other engines (`cuentas.excluida`).

`google.py` is the reference. A connector module exposes `NOMBRE`, `agregar`, `quitar`, `probar`,
`cuentas`, `plan` (pure: permission + granted scopes → what the pass holds; unit-test it) and `pase`.
Drop the module in this folder (or in `$ALMA_HOME/_comun/plugins/connectors/`): `alma plugins` lists it.

## Adding GitHub, Linear or Slack (not built yet)

| | Long-lived secret in the vault | Short-lived pass | Wrapper |
|---|---|---|---|
| **GitHub** | a GitHub App's private key (preferred) or an OAuth refresh token | an installation token (1 h) limited to chosen repos and permissions (`POST /app/installations/{id}/access_tokens` with `repositories` and `permissions`) | `bin/pase/gh` sets `GH_TOKEN` from the pass |
| **Linear** | an OAuth app refresh token (`actor=app` if the agent should act as itself) | an access token from the refresh grant; Linear scopes `read` vs `write`/`issues:create` map to `solo_leer` | `bin/pase/lin` (or MCP env) sets `LINEAR_API_KEY` |
| **Slack** | a bot or user refresh token (token rotation on) | the 12-hour access token from `oauth.v2.access` with `grant_type=refresh_token` | an MCP server or CLI started with `SLACK_TOKEN` from the pass |

For services whose tokens cannot be downscoped per request, `plan` should pick the narrowest token the
person created and the wrapper should carry the allowlist (as gog's `--enable-commands` does here).
Use `alma/vault.py` for storage (a connector without its own keyring can keep an encrypted JSON there,
using the vault key) and never print a token: keep them in variables and files with mode 0600.
