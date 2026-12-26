# pairclerk review console user manual

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only.

> All names, record numbers, messages and other values in this manual and its screenshots are synthetic examples generated for demonstration. They do not describe real people.

This manual covers the tenant-scoped review console. The command line is described in the README.
A Rust port of the same experiment lives under `rust/` and keeps the same review-only posture.

## Contents

1. Getting started and sign-in
2. Navigation
3. Role-based use cases
4. Workflow use cases
5. Errors and troubleshooting
6. Security and privacy
7. AI kill switch
8. Glossary

## 1. Getting started and sign-in

The pairclerk review console is a tenant-scoped web interface for the clerical review queue. It has
the same meaning as the command-line `pairclerk reviews`, `pairclerk accept` and `pairclerk reject`: accepting a
review merges the two clusters, rejecting marks the pair distinct, and nothing is ever linked automatically.

Your operator creates a sign-in token for you and starts the console:

```bash
pairclerk ui-user --actor ada --role reviewer --tenant experiment     # prints the token once + a config entry
export PAIRCLERK_UI_USERS='<entry printed above>'                     # or PAIRCLERK_UI_USERS_FILE=/path
pairclerk ui --database-url-file /secure/db.url                        # http://127.0.0.1:8093
```

1. Open the address your operator gives you (by default `http://127.0.0.1:8093`).
2. Paste your **sign-in token** and choose **Sign in**. Only a SHA-256 digest of the token is stored in
   the configuration, so a lost token cannot be recovered: ask for a new one.
3. You arrive at **Tenants**: the tenants you may work in, with open, expired, merged and distinct counts.
4. Choose **Sign out** when you finish. Sessions end after 15 minutes idle or after 8 hours.

![Figure: Sign-in page](images/ui/01-login.png)

## 2. Navigation

The top bar shows the product name, the pages your role can use, who you are signed in as, and **Sign out**. A yellow banner reminds you that the system holds synthetic data only. Pages adapt to narrow screens and follow your system's light or dark setting. Press Tab once on any page to reveal a **Skip to content** link.

| Menu item | What it shows | Who sees it |
|---|---|---|
| Tenants | Your tenants with review counts, links to each queue and decision log | viewer, reviewer |
| Review queue (per tenant) | Open reviews, highest score first, with blocking passes and expiry | viewer, reviewer |
| Review (compare) | Summary, side-by-side normalized values, recorded field-level evidence, decision history, and the decision forms | viewer (read-only), reviewer |
| Decision log (per tenant) | Recent accept and reject decisions with reviewer and rationale | viewer, reviewer |

![Figure: Tenants page](images/ui/02-reviewer-home.png)

## 3. Role-based use cases

Roles are assigned outside the UI by an administrator. The UI enforces the same rules as the API on the server: hidden menu items are a convenience, not the protection.

| Action | viewer | reviewer |
|---|---|---|
| See own tenants, queues, reviews, decision logs | yes | yes |
| Accept: merge clusters (rationale + confirmation) | no | yes |
| Reject: mark distinct (rationale + confirmation) | no | yes |
| Anything in a tenant not listed for you | no (404) | no (404) |

### Viewer

**Can see**

- The tenants listed for you, their queues, reviews and decision logs

**Can do**

- Inspect evidence and history

**Denied**

- Accepting or rejecting (forms are not shown and the server answers 403)
- Any tenant not listed for you: it looks exactly like a tenant that does not exist (404), so tenant names cannot be discovered

![Figure: A viewer sees the evidence and a read-only notice](images/ui/11-viewer-read-only.png)

### Reviewer

**Can see**

- Everything a viewer sees, for the reviewer's own tenants

**Can do**

- Accept a review (merge two current singleton clusters) with a written rationale and confirmation
- Reject a review (mark distinct) with a written rationale and confirmation

**Denied**

- Any tenant not listed for the reviewer (404)
- Expired reviews: they can be inspected but not decided
- Unmerge: an explicit reviewed unmerge is a separate command-line operation

![Figure: Another tenant's queue is indistinguishable from a missing one](images/ui/10-other-tenant-not-found.png)

## 4. Workflow use cases

Each workflow below is an end-to-end example with synthetic data. Screenshots were taken from a local demo of this branch.

### Reviewer resolves an ambiguous match

*Who:* a reviewer for tenant `experiment`

1. On **Tenants**, choose **experiment**. The queue lists open reviews, highest score first.

![Figure: Open review queue for one tenant](images/ui/03-reviewer-queue.png)

2. Choose **Compare** on review 2. The summary shows the raw score (uncalibrated log-odds), what the matcher proposed, the blocking passes and when the review expires. Protected identifiers are never shown; only whether their equality index is equal.
3. Read the **side-by-side comparison** of normalized values (green rows equal, red rows differ) and the **field-level evidence** the matcher recorded with the candidate (per-field outcome, contribution and m/u probabilities, when recorded).

![Figure: Side-by-side comparison](images/ui/04-reviewer-compare.png)

4. Here the given name and day of birth differ by a typing slip. Under **Accept: merge clusters**, write the rationale and tick the confirmation box, then choose **Accept and merge**.

![Figure: Accept with rationale and confirmation](images/ui/05-reviewer-accept-confirm.png)

5. The review is now *merged*; the message shows the merge edge, and the decision history lists you, the time and your rationale.

![Figure: Accepted review with decision history](images/ui/06-reviewer-accepted.png)

### Reviewer keeps two records distinct

*Who:* a reviewer

1. Open review 3. Under **Reject: mark distinct**, write the rationale (here: twins with similar names), tick the confirmation and choose **Reject as distinct**.

![Figure: Reject with rationale and confirmation](images/ui/07-reviewer-reject-confirm.png)

![Figure: Rejected review](images/ui/08-reviewer-rejected.png)

2. Open **Decision log** for the tenant to see both decisions.

![Figure: Decision log](images/ui/09-decision-history.png)

### Dark mode

![Figure: Comparison in dark mode](images/ui/04-reviewer-compare-dark.png)

## 5. Errors and troubleshooting

| What you see | What it means and what to do |
|---|---|
| No decision forms on a review | The review was already decided or has expired. Expired reviews must be regenerated by the matcher; they cannot be decided here. |
| "The pair already shares a cluster" / accept refused (409 or 400) | Only two current singleton clusters can be merged. Someone else may have merged one of them; reload the review. |
| A tenant you expect is "Not found" | It is not listed for you in `PAIRCLERK_UI_USERS`. Ask your operator. |
| You are sent back to the sign-in page | Your session ended: 15 minutes without activity, 8 hours in total, sign-out, a server restart, or your token was revoked or your role changed. Sign in again. |
| "Your form expired or was not sent from this site" (403) | The page was open too long, you signed in again in another tab, or the form was submitted from another site. Reload the page and repeat the action. |
| "Tick the confirmation box" or "A reason is required" (400) | Consequential actions need the confirmation box ticked and, where shown, a written reason. Nothing was changed. |
| "Not permitted" (403) | Your role does not include this page or action. The navigation only shows what your role can use; ask an administrator if you need more access. |
| "Not found" (404) for a record you expected | The record does not exist or is outside what you are allowed to see. The UI deliberately does not say which, so record ids cannot be probed. |
| "Too many attempts" (429) on sign-in | More than 10 sign-in attempts from your address in a minute. Wait a minute and try again. |
| "Invalid Host header" (400) | The UI was opened under a host name it was not started with. Use the address your administrator gave you (default http://127.0.0.1:<port>). |
| "Something went wrong" (500) | An unexpected error. No details are shown or logged with record values; tell your administrator the time it happened. |

## 6. Security and privacy

* Sign-in sessions are held on the server. Your browser only keeps a random session cookie that scripts
  cannot read (`HttpOnly`, `SameSite=Strict`, and `Secure` when served over HTTPS).
* Every form carries an anti-forgery (CSRF) token, and cross-site submissions are refused.
* Pages run no JavaScript at all. A strict Content Security Policy blocks scripts, framing and remote
  content; all styling is served locally.
* Every value shown is escaped, so text typed into a record cannot run as code in someone else's browser.
* Every record you open is authorized on the server for your role (and, where relevant, your tenant,
  ownership or care relationship). Changing a number in the address bar does not reveal other records.
* Server logs record only the method, the page name and the status code: no record values, names,
  free text or credentials.
* By default the UI listens only on this computer (127.0.0.1). Wider access requires TLS and an explicit
  list of allowed host names.

## 7. AI kill switch

The web UI does not use AI. It never imports or calls the optional AI access layer, and it works the same whether AI access is enabled or disabled. The AI kill switch is unchanged: AI access is **off unless `REPO_AI_ENABLED=1`**, and **`REPO_AI_DISABLED=1` always turns it off**, even when a model URL, model name or API key is configured. With AI disabled, every page and workflow in this manual works exactly as described. See [AI_ACCESS.md](AI_ACCESS.md).

## 8. Rust port (same experiment, same safety rules)

The Rust binaries are built from `rust/`:

```bash
cd rust
cargo build --release
./target/release/pairclerk evaluate --output /tmp/evaluation.json
./target/release/pairclerk ui-user --actor ada --role reviewer --tenant experiment
```

Roles and workflows are the same as the Python console: viewers inspect, reviewers accept or reject with a rationale, and tenants outside the signed-in list return 404. Automatic linking stays off. TCP database URLs still require TLS 1.3 and hostname verification.

Optional AI is compiled only with `--features ai` and stays off unless `REPO_AI_ENABLED=1`. `REPO_AI_DISABLED=1` always wins. The matcher never calls a model. AI tools are read-only: they can explain a pair, draft a clerical rationale, suggest review priority, and summarise evaluation metrics. A named human still decides.

## 9. Glossary

| Term | Meaning |
|---|---|
| Tenant | An isolated set of records and reviews; reviewers are limited to listed tenants |
| Review | A candidate pair the matcher could not decide automatically |
| Cluster | The records currently believed to be one person |
| Accept / merge | Join two singleton clusters (same as `pairclerk accept`) |
| Reject / distinct | Record that two records are different people (same as `pairclerk reject`) |
| Merge edge | The append-only record of a merge, used by a later reviewed unmerge |
| Raw score | Uncalibrated Fellegi-Sunter log-odds; not a probability |
| Blocking pass | The candidate-generation rule that paired the two records |
| m / u | Probabilities that a field agrees for matches (m) and non-matches (u) |
| Protected identifier | An identifier stored only as an equality index; its value is never shown |

---

Copyright 2026 Roy Woods. Synthetic example data only. Not a clinical MPI. Not MatchWare.
