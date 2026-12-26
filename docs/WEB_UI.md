# pairclerk review console web UI: developer specification

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only.

## 1. Scope and clean-room statement

A tenant-scoped, server-rendered review console with the same semantics as the command-line `reviews`, `accept` and `reject` commands. Standard library UI core; it re-uses the existing SQLAlchemy engine and repository functions. No automatic linking is possible from the console.

The UI was designed new on top of the existing API. No layouts, screen dumps or form definitions from CPI (.frx/BMP), A-Frame, Sapphire or VB forms were copied or consulted for layout; the visual design is the shared "Woods UI" design system used by all seven repositories.

## 2. Architecture

`pairclerk.webui` is the shared UI core. `pairclerk.review_console` holds reviewer configuration (`PAIRCLERK_UI_USERS` / `PAIRCLERK_UI_USERS_FILE` entries `actor:role:tenant1|tenant2:sha256`), token authentication (constant-time digest comparison) and read queries (counts, review detail, recent decisions). `pairclerk.web.ReviewConsole` defines the pages. Accept calls `repository.review_merge` and reject calls `repository.resolve_distinct`, exactly like the CLI, with the signed-in reviewer as actor and the mandatory rationale. Every query is filtered by the tenant in the path, and the tenant is checked against the reviewer's list before any query; out-of-scope tenants and reviews return the same 404 as missing ones.

## 3. Files

| Path | Purpose |
|---|---|
| src/pairclerk/webui.py | Shared UI core |
| src/pairclerk/web.py | Pages and `create_ui(engine)` |
| src/pairclerk/review_console.py | Reviewer config, authentication, read queries |
| src/pairclerk/cli.py | `ui` and `ui-user` sub-commands |
| tests/test_web_ui.py, tests/test_webui_core.py | Page, flow, tenant-isolation and security tests (PostgreSQL tests need `PAIRCLERK_TEST_DATABASE_URL`) |
| docs/USER_MANUAL.md, docs/USER_MANUAL.docx, docs/images/ui/ | End-user manual and screenshots |

## 4. Pages and routes

| Method | Path | Minimum role | API used | Purpose |
|---|---|---|---|---|
| GET | / | viewer | review_counts | Tenants |
| GET | /t/{tenant}/reviews | viewer | open_reviews | Queue |
| GET | /t/{tenant}/reviews/{id} | viewer | review_detail | Compare and history |
| POST | /t/{tenant}/reviews/{id}/accept | reviewer | review_merge | Accept (rationale + confirmation) |
| POST | /t/{tenant}/reviews/{id}/reject | reviewer | resolve_distinct | Reject (rationale + confirmation) |
| GET | /t/{tenant}/decisions | viewer | recent_decisions | Decision log |

## 5. Running

```bash
pairclerk ui-user --actor ada --role reviewer --tenant experiment
PAIRCLERK_UI_USERS_FILE=/secure/ui-users pairclerk ui --database-url-file /secure/db.url   # 127.0.0.1:8093
```

## 6. Security controls

| Control | Implementation |
|---|---|
| Authentication | Sign-in with an API token (`create-token`), compared in constant time; server-side session |
| Reviewer tokens | Only SHA-256 digests are configured; tokens are shown once by `ui-user`; tenants are an explicit allow-list per reviewer |
| Sessions | In-memory, random 256-bit id, rotated at sign-in; idle 15 min, absolute 8 h; revalidated against the token store on every request (revoked token or changed role ends the session) |
| Cookie | `ui_session`, `HttpOnly; SameSite=Strict; Path=/`, plus `Secure` under TLS |
| Authorization | Every page declares a minimum role; every object is fetched through the API route table as the signed-in principal, so object-level checks and audit are the API's |
| CSRF | Per-session token in every POST form, `hmac.compare_digest`; `Sec-Fetch-Site`/`Origin` same-origin checks (`Origin: null` accepted only with `Sec-Fetch-Site: same-origin`) |
| XSS | Escape-by-default renderer (`Markup` only for trusted fragments), no JavaScript, strict CSP |
| Headers | CSP `default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`, nosniff, DENY, no-referrer, no-store, COOP, CORP, Permissions-Policy, HSTS under TLS |
| Input | `application/x-www-form-urlencoded` only, 64 KB cap, PUT/DELETE refused (405) |
| Abuse | Sign-in limited to 10 attempts per minute per client address |
| Host | Host header allow-list (loopback names by default, `--allowed-host` to add) |
| Bind | 127.0.0.1 by default; a non-loopback bind needs TLS (`--tls-cert/--tls-key`) or `--behind-tls-proxy`, and `--allowed-host` |
| Logging | Method, route name and status only; never values, query strings, form fields or tokens |
| Errors | Generic messages; validation messages only for 400; no stack traces to the browser |
| Confirmation | Consequential actions require a ticked confirmation box and (where the API can store it) a written reason; the actor comes from the session, never from the form |

## 7. Design system and accessibility

* One local stylesheet (`ui.css`): CSS custom properties, light and dark themes via `prefers-color-scheme`, system font stack, no web fonts, images or remote assets.
* Colour pairs meet WCAG 2.1 AA contrast (4.5:1 text, 3:1 UI components); visible `:focus-visible` outline; skip link; landmarks (`header`, `nav`, `main`, `footer`); every input has a `<label>`; tables have captions and `scope` on header cells; status is never conveyed by colour alone.
* Responsive: wrapping app bar, cards and grids collapse to one column, wide tables scroll inside `.table-wrap`; `prefers-reduced-motion` honoured; print styles hide navigation and forms.
* No JavaScript framework and no JavaScript at all, so the CSP has no `script-src`.

## 8. Testing

`PAIRCLERK_TEST_DATABASE_URL=... python -m pytest` runs the existing suite plus `tests/test_web_ui.py` (queue, compare, accept and reject flows matching the CLI, viewer negatives, cross-tenant IDOR on queue, review, accept and reject, expired reviews, escaping) and `tests/test_webui_core.py`.

## 9. Extending the UI

Every new page must take the tenant from the path through `_tenant()` and filter every query by it; add a cross-tenant negative test for each new route.

## 10. AI kill switch

The web UI does not use AI. It never imports or calls the optional AI access layer, and it works the same whether AI access is enabled or disabled. The AI kill switch is unchanged: AI access is **off unless `REPO_AI_ENABLED=1`**, and **`REPO_AI_DISABLED=1` always turns it off**, even when a model URL, model name or API key is configured. With AI disabled, every page and workflow in this manual works exactly as described. See [AI_ACCESS.md](AI_ACCESS.md).

## 11. Residual risks and known gaps

* Sessions are in memory and single-process; reviewer configuration is read at start-up (restart to revoke a token).
* Field-level evidence is shown only when the matcher recorded it with the candidate.
* Unmerge is not offered in the console (command line only, by design).

## 12. User documentation

The end-user manual is [USER_MANUAL.md](USER_MANUAL.md); `USER_MANUAL.docx` is generated from it with the screenshots embedded. Screenshots live in `docs/images/ui/`.

---

Copyright 2026 Roy Woods.
