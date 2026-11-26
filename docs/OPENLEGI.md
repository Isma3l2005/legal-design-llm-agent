# OpenLegi external legal sources

Status: client and probe added, not wired into the default pipeline.

`openlegi_client.py` is a cached REST client for `https://mcp.normatic.fr/api/v1`.
The same token also opens the provider's MCP servers, but the application uses
the REST gateway because it is simpler to test, cache and audit.

## What the API offers

| Corpus | Endpoint | Use |
|---|---|---|
| Judicial decisions | `jj/search`, `jj/decisions/{id}` | Case law search and full text |
| Citation graph | `jj/decisions/{id}/citations`, `cite-par` | Articles cited by a decision, decisions citing it |
| Legislation | `legi/recherche/code`, `legi/recherche/codes` | Exact articles, version at a date, official Légifrance link |
| Administrative justice | `ja/search` | Conseil d'État and administrative decisions |
| EU law | `eurlex/search`, `eurlex/doc/{celex}` | EU acts, passages, versions, citations |
| Collective agreements | `kali/search` | Sector agreements by IDCC |
| Company agreements | `accords/search` | Company-level agreements |
| CNIL and Conseil constitutionnel | `pfds/{fond}/search` | CNIL deliberations and constitutional decisions |

The article endpoint is the immediately useful one. A call such as
`code_name=Code civil`, `search=1674`, `champ=NUM_ARTICLE` returns the exact
text, its state (`VIGUEUR`), its start date, its section path, the official
Légifrance URL and the corpus update timestamp. The audited sale case already
depends on that exact article and on the words `sept douzièmes` and
`rescision`.

## Configuration

Add to `.env`:

```bash
OPENLEGI_API_URL=https://mcp.normatic.fr/api/v1
OPENLEGI_TOKEN=...
```

The token in the original request has been exposed in chat. Rotate it before
using it for anything real.

Never commit `.env`. The client reads `OPENLEGI_TOKEN` from the environment.
The cache lives in `data/openlegi_cache/`, which is ignored.

## Probe

```bash
python scripts/openlegi_probe.py --article "Code civil" 1674
python scripts/openlegi_probe.py --query "clause de non-concurrence" --limit 3
python scripts/openlegi_probe.py --decision 649e75a5f84a5e05db33e551
python scripts/openlegi_probe.py --citations 649e75a5f84a5e05db33e551
```

The probe prints the quota from the response headers. The quota is 500 calls
per month, shared between REST and MCP for the same corpora.

## Integration plan

### Phase 1: exact statute resolution

Use `OpenLegi.article(code_name, number, as_of)` when a contract cites an
article by number. Attach:

- `official_url`
- `state`
- `version_start`
- `corpus_updated_at`

Compare the returned text to the local corpus quote. If they differ, flag a
stale local corpus or a wrong article. This is a verification improvement, not
new legal content. One call per cited article, cached.

### Phase 2: jurisprudence layer

For a clause theme, call `jj/search` with a small limit, then fetch full text
only for the two or three decisions that will be shown. Store them as a
separate evidence class:

- `external_case_law`, not `statute`;
- a case label (`Chambre Sociale, Riom, 2023-06-27, n° 21/00620`);
- the exact passage quoted, with its source URL;
- `verification: cited` until a human checks that the passage supports the
  claim.

Never treat a snippet as a quotation. Snippets contain `<mark>` tags and are
search evidence only.

### Phase 3: citation graph, cautiously

`citations` lists the articles a decision cites. It does not resolve the text
or the applicable version. `cite-par` gives later decisions that cite the case.
Use it for a "still cited" or "subsequent history" signal, not as proof that a
rule is current.

### Phase 4: domain corpora

Only when the contract family calls for it:

- `kali` for collective agreements and employment clauses;
- `pfds/cnil` for data protection and retention;
- `eurlex` for EU instruments.

Do not query all corpora on every analysis. Each call consumes the monthly
quota.

## Quota and failure behaviour

- 500 calls per month, shared.
- Cache every request by URL and parameters.
- Cap an analysis at about 6 calls: two article resolutions, two decision
  fetches, one citation graph, one fallback search.
- Read `X-Quota-Used` and display it in the UI.
- On 429 or 5xx, retry at most twice, then fall back to the local corpus.
- Never call OpenLegi during rendering. The folio must render from saved data.

## What not to do

- Do not replace the local corpus. It keeps the pipeline usable offline and
  keeps the firewall's quote object stable.
- Do not present a case-law snippet as a verified citation.
- Do not treat `solution` or `publication` flags as a legal conclusion.
- Do not query jurisprudence for every claim. Retrieve it for the clause theme,
  then quote it once.
- Do not log the token or put it in a query string.
