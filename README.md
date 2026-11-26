# Legal Design v2 (Suisse & Contrats)

Pipeline d'analyse contractuelle vérifiable, d'ancrage légal fédéral suisse (**Fedlex CH**) et de composition éditoriale **A4 Typst** avec espace de revue avocat split-pane.

---

## Aperçu

### Espace de revue Avocat (Split-Pane)
Texte source ancré par clause et recherche Fedlex FTS5 à gauche, synthèse éditable vérifiée, journal d'audit immuable et aperçu PDF Typst en direct à droite.

![Interface web Legal Design v2 — Espace de revue split-pane](docs/assets/web_interface.png)

### Exemple de rendu éditorial A4 (Typst)
Extrait (page 1) du dossier généré pour un contrat de mandat suisse en CHF (`v2/samples/mandat_suisse_ir.json`), avec chiffres clés, délais et ancrages légaux vérifiés.

<p align="center">
  <img src="docs/assets/sample_result_p1.png" alt="Exemple de rendu PDF A4 Typst — Mandat suisse" width="720" />
</p>

---

## Architecture v2

| Composant | Rôle | Fichier clé |
| --- | --- | --- |
| **Schéma typé** | Représentation intermédiaire `ContractIR v2.0.0` (zéro mise en forme, provenances verbatim obligatoires, états explicites) | [schema.py](v2/schema.py) |
| **Ingestion** | Lecture PDF (numéros de page par clause, détection de pages scannées + fallback OCR), DOCX, TXT/MD, comptage des `[CHAMPS]` vides, garde contre l'injection de prompt | [ingest.py](v2/ingest.py) |
| **Anonymiseur art. 321 CP** | Masquage local des entités, IBAN (`CH...`), IDE (`CHE-...`), e-mails et téléphones avant tout appel cloud, suivi d'une restauration déterministe | [redact.py](v2/redact.py) |
| **Corpus Fedlex SQLite** | Base SQLite WAL + FTS5 BM25 (2 844 articles officiels CO, CC, LPD, LCD, LSFin avec date de version & liens `fedlex.admin.ch`), extraction exacte d'articles cités, expansion conceptuelle et RRF dense optionnel | [corpus.py](v2/corpus.py) |
| **Extracteur LLM** | Extraction structurée JSON (`gemma4:31b-cloud` par défaut ou Ollama local `--local`), découpage parallèle des contrats longs (`> 28k` car.), couverture 100 % des clauses | [extract.py](v2/extract.py) |
| **Vérificateur 2 niveaux** | Contrôle verbatim par clause (`wrong_clause` vs `quote_not_found`), parité devises/montants (`CHF` / `EUR`), qualificatifs (`ouvrés` / `ouvrables` / `calendaires`, `effectivement encaissé`), polarité du silence, détection d'acteurs étrangers, pare-feu Fedlex et NLI optionnel | [verify.py](v2/verify.py) |
| **Moteur Typst A4** | Compilation native via `typst-py` (`~125–150 ms` par PDF A4), bandeau `MODÈLE NON COMPLÉTÉ`, cartes Fedlex insécables, badges `⚠ Non lié` / `? Date non fixée`, `verify_pdf()` | [brief.typ](v2/render_typst/brief.typ) / [renderer.py](v2/render_typst/renderer.py) |
| **Workspace Avocat** | Serveur HTTP stdlib split-pane : texte source + recherche Fedlex à gauche, synthèse éditable avec audit trail immuable + onglet **Aperçu PDF Typst** en direct et modale **Analyser un contrat** à droite | [server.py](v2/web/server.py) / [index.html](v2/web/index.html) |

---

## Prérequis & Installation

- Python `3.9+` (`.venv` configurée)
- Dépendances Python :

```bash
source .venv/bin/activate
pip install -e ".[dev]"
# Optionnel pour PDF scannés :
pip install -e ".[ocr]"
```

Configuration `.env` (exemple pour modèle cloud ou local) :

```bash
cp .env.example .env
```

- Cloud (`gemma4:31b-cloud`) : définir `LDA_LLM_HOST`, `LDA_API_KEY` et `LDA_MODEL`. Activer `--anonymize` pour masquer localement noms de parties, IBAN, IDE, e-mails et téléphones (art. 321 CP / art. 13 LLCA).
- Local (zéro sortie réseau) : utiliser `--local` avec un modèle Ollama installé sur `OLLAMA_HOST=http://localhost:11434`.

---

## Utilisation CLI (`v2.cli`)

### 1. Lancer l'espace de revue Split-Pane Avocat

```bash
PYTHONPATH=. .venv/bin/python -m v2.cli serve --port 8765
```

Ouvrir `http://127.0.0.1:8765` :
- Sélecteur de contrat pré-vérifiés ([mandat_suisse_ir.json](v2/samples/mandat_suisse_ir.json), [pacte_modele_ir.json](v2/samples/pacte_modele_ir.json), [donnees_ch_ir.json](v2/samples/donnees_ch_ir.json))
- Bouton **Analyser un contrat** (upload PDF / DOCX / TXT / MD ou texte collé, juridiction `CH` / `CONTRACT_ONLY` / `FR`, bascule **Anonymiser art. 321 CP**)
- Édition en ligne journalisée dans `audit.edits` + onglet **Aperçu PDF Typst** et bouton **Exporter PDF** recalculé en direct

### 2. Analyser un contrat en ligne de commande

```bash
PYTHONPATH=. .venv/bin/python -m v2.cli analyze \
  tests/fixtures/contrats-test-fixtures/04-mandat-suisse-conseil-chf.txt \
  --out-dir outputs/mandat_suisse \
  --jurisdiction CH \
  --model gemma4:31b-cloud \
  --anonymize \
  --png
```

Options utiles :
- `--jurisdiction CONTRACT_ONLY` : analyse strictement contractuelle sans injection légale externe
- `--local` : exécution locale sans appel réseau externe
- `--entailment` : vérification NLI niveau 2 sur chaque fait conservé
- `--strict` : code de sortie non nul si un fait demeure `unbound`

### 3. Recompiler ou vérifier un `ContractIR` existant (100 % déterministe)

```bash
PYTHONPATH=. .venv/bin/python -m v2.cli verify v2/samples/mandat_suisse_ir.json --strict
PYTHONPATH=. .venv/bin/python -m v2.cli render v2/samples/mandat_suisse_ir.json outputs/mandat.pdf --png-prefix mandat_p
```

---

## Tests & Qualité

```bash
.venv/bin/ruff check v2 scripts
PYTHONPATH=. .venv/bin/python -m pytest -q
```

Scripts de mise à jour des corpus sources conservés dans [scripts/](scripts/) : `fetch_swiss_corpus.py`, `fetch_legifrance_corpus.py`, `fetch_eurlex_corpus.py`, `extract_worldcc_library.py`.
