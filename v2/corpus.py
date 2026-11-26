"""Hybrid Legal Corpus for v2 (SQLite FTS5 BM25 + In-Memory Cosine RRF + Exact Lookup).

Zero external vector DB daemon or file lock required.
Supports:
- CH: Official Swiss Federal Law via Fedlex (CO, CC, LPD, LCD, LSFin — 2,844 articles)
- FR: French/EU corpus (Code civil, Code de commerce, MAR — when selected)
- ALL: Both CH + FR corpora
- CONTRACT_ONLY: Empty statutory index (zero external law injection)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SWISS_JSON = ROOT / "data" / "processed_corpus" / "swiss_legal_corpus.json"
DEFAULT_FRENCH_JSON = ROOT / "data" / "processed_corpus" / "clean_legal_corpus.json"
DEFAULT_DB_PATH = ROOT / "data" / "processed_corpus" / "swiss_fedlex.sqlite"
DEFAULT_SWISS_EMBED_CACHE = ROOT / "data" / "processed_corpus" / "swiss_embed_cache.jsonl"
DEFAULT_SWISS_NPZ = ROOT / "data" / "processed_corpus" / "swiss_vectors.npz"

CODE_ALIASES = {
    "co": "Code des obligations (CO)",
    "code des obligations": "Code des obligations (CO)",
    "code des obligations (co)": "Code des obligations (CO)",
    "rs 220": "Code des obligations (CO)",
    "sr 220": "Code des obligations (CO)",
    "cc": "Code civil suisse (CC)",
    "code civil suisse": "Code civil suisse (CC)",
    "code civil suisse (cc)": "Code civil suisse (CC)",
    "rs 210": "Code civil suisse (CC)",
    "lpd": "Loi fédérale sur la protection des données (LPD)",
    "nlpd": "Loi fédérale sur la protection des données (LPD)",
    "loi fédérale sur la protection des données": "Loi fédérale sur la protection des données (LPD)",
    "loi fédérale sur la protection des données (lpd)": "Loi fédérale sur la protection des données (LPD)",
    "rs 235.1": "Loi fédérale sur la protection des données (LPD)",
    "lcd": "Loi fédérale contre la concurrence déloyale (LCD)",
    "loi fédérale contre la concurrence déloyale": "Loi fédérale contre la concurrence déloyale (LCD)",
    "loi fédérale contre la concurrence déloyale (lcd)": "Loi fédérale contre la concurrence déloyale (LCD)",
    "rs 221.301": "Loi fédérale contre la concurrence déloyale (LCD)",
    "lsfin": "Loi fédérale sur les services financiers (LSFin)",
    "finsa": "Loi fédérale sur les services financiers (LSFin)",
    "loi fédérale sur les services financiers": "Loi fédérale sur les services financiers (LSFin)",
    "loi fédérale sur les services financiers (lsfin)": "Loi fédérale sur les services financiers (LSFin)",
    "rs 950.1": "Loi fédérale sur les services financiers (LSFin)",
    "code civil": "Code civil",
    "c.civ": "Code civil",
    "code de commerce": "Code de commerce",
    "c.com": "Code de commerce",
}

SHORT_LABELS = {
    "Code des obligations (CO)": "CO",
    "Code civil suisse (CC)": "CC",
    "Loi fédérale sur la protection des données (LPD)": "LPD",
    "Loi fédérale contre la concurrence déloyale (LCD)": "LCD",
    "Loi fédérale sur les services financiers (LSFin)": "LSFin",
    "Code civil": "C. civ.",
    "Code de commerce": "C. com.",
}

_CITED_ART_RE = re.compile(
    r"(?:articles?|art\.?)\s+"
    r"((?:[LRA]\.?\s*)?\d+[a-z]?(?:[-–]\d+)?(?:bis|ter|quater)?"
    r"(?:\s*(?:al\.?\s*\d+(?:\s*let\.?\s*[a-z])?))?"
    r"(?:\s*(?:,|et|à|ss\.?)\s*(?:[LRA]\.?\s*)?\d+[a-z]?(?:[-–]\d+)?(?:bis|ter|quater)?)*)"
    r"\s*(?:du|de la?|au|aux)?\s*"
    r"(code des obligations|code civil suisse|loi fédérale sur la protection des données|"
    r"loi fédérale contre la concurrence déloyale|loi fédérale sur les services financiers|"
    r"\bCO\b|\bCC\b|\bn?LPD\b|\bLCD\b|\bLSFin\b|code civil|code de commerce)",
    re.IGNORECASE,
)

_CONCEPT_RULES: Tuple[Tuple[str, str], ...] = (
    (
        r"peine\s+conventionnelle|clause\s+p[ée]nale|p[ée]nalit[ée]|indemnit[ée]\s+forfaitaire",
        "peine conventionnelle réduction juge inexécution",
    ),
    (
        r"r[ée]vocation|r[ée]pudiation|temps\s+inopportun|\bmandat\b",
        "mandat révoqué répudié temps inopportun indemniser dommage diligence",
    ),
    (
        r"donn[ée]es\s+personnelles|sous-traitant|violation\s+de\s+la\s+s[ée]curit[ée]|\bn?LPD\b|PFPDT",
        "traitement données personnelles sous-traitant sécurité violation communication",
    ),
    (
        r"prohibition\s+de\s+faire\s+concurrence|non-concurrence|confidentialit[ée]",
        "prohibition de faire concurrence temps lieu secret confidentialité",
    ),
    (
        r"plafond|exon[ée]ration|faute\s+grave|\bdol\b|responsabilit[ée]",
        "responsabilité dommage faute grave dol libérer d'avance inexécution",
    ),
    (
        r"conditions\s+g[ée]n[ée]rales|disproportion\s+notable|concurrence\s+d[ée]loyale",
        "conditions commerciales abusives bonne foi disproportion notable",
    ),
    (
        r"recette|proc[èe]s-verbal|d[ée]faut|garantie|ouvrage|pr[ée]emption|actions\s+nominatives",
        "garantie défauts ouvrage réception actions nominatives juste motif",
    ),
)


def canon_code(raw: str) -> str:
    key = re.sub(r"\s+", " ", (raw or "").strip().lower())
    return CODE_ALIASES.get(key, (raw or "").strip())


def short_label(code: str, article: str) -> str:
    cc = canon_code(code)
    short = SHORT_LABELS.get(cc, cc)
    return f"{short} art. {article}"


def normalize_article(raw: str) -> str:
    s = (raw or "").strip()
    s = re.sub(r"^\s*(?:articles?|art\.?)\s*", "", s, flags=re.I)
    s = re.sub(r"\s+(?:al\.?|alin[ée]a|let\.?|lettre|ch\.?|chiffre)\s*.*$", "", s, flags=re.I)
    return re.sub(r"[\s.]+", "", s)


def extract_cited_articles(text: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    seen = set()
    for m in _CITED_ART_RE.finditer(text or ""):
        code = canon_code(m.group(2))
        raw_list = re.sub(r"\bal\.?\s*\d+(?:\s*let\.?\s*[a-z])?", "", m.group(1), flags=re.I)
        raw_list = re.sub(r"\bss\.?", "", raw_list, flags=re.I)
        for part in re.split(r"\s*(?:,|et|à)\s*", raw_list):
            art = normalize_article(part.replace("–", "-"))
            if not art or not re.search(r"\d", art):
                continue
            key = (code, art)
            if key not in seen:
                seen.add(key)
                out.append(key)
    return out


class SwissCorpusDB:
    """SQLite FTS5 + optional in-memory dense cosine RRF legal corpus."""

    def __init__(
        self,
        db_path: Path = DEFAULT_DB_PATH,
        source_json: Path = DEFAULT_SWISS_JSON,
        french_json: Path = DEFAULT_FRENCH_JSON,
        include_french: bool = False,
    ):
        self.db_path = Path(db_path)
        self.source_json = Path(source_json)
        self.french_json = Path(french_json)
        self.include_french = include_french
        self._vec_matrix: Optional[np.ndarray] = None
        self._vec_keys: List[Tuple[str, str]] = []
        self._ensure_built()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _ensure_built(self) -> None:
        if self.db_path.exists() and self.db_path.stat().st_size > 10_000:
            return
        if not self.source_json.exists():
            raise FileNotFoundError(
                f"Swiss Fedlex JSON not found at {self.source_json}. Run scripts/fetch_swiss_corpus.py."
            )
        self.rebuild()

    def rebuild(self) -> int:
        entries = list(json.loads(self.source_json.read_text(encoding="utf-8")))
        if self.include_french and self.french_json.exists():
            entries.extend(json.loads(self.french_json.read_text(encoding="utf-8")))

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.db_path.exists():
            self.db_path.unlink()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE articles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL,
                    short_code TEXT NOT NULL,
                    article TEXT NOT NULL,
                    heading TEXT NOT NULL DEFAULT '',
                    text TEXT NOT NULL,
                    rs_number TEXT NOT NULL DEFAULT '',
                    version_date TEXT NOT NULL DEFAULT '',
                    official_url TEXT NOT NULL DEFAULT '',
                    jurisdiction TEXT NOT NULL DEFAULT 'CH',
                    UNIQUE(code, article)
                );
                CREATE VIRTUAL TABLE articles_fts USING fts5(
                    code,
                    short_code,
                    article,
                    heading,
                    text,
                    content='articles',
                    content_rowid='id',
                    tokenize='unicode61 remove_diacritics 2'
                );
                """
            )
            rows = []
            for e in entries:
                cc = canon_code(e.get("code", ""))
                art = normalize_article(str(e.get("article", "")))
                rows.append(
                    (
                        cc,
                        SHORT_LABELS.get(cc, cc),
                        art,
                        e.get("heading", "") or "",
                        e.get("text", "") or "",
                        e.get("rs_number", "") or "",
                        e.get("version_date", "") or "",
                        e.get("official_url", "") or "",
                        e.get("jurisdiction", "CH") or "CH",
                    )
                )
            conn.executemany(
                """
                INSERT OR REPLACE INTO articles
                (code, short_code, article, heading, text, rs_number, version_date, official_url, jurisdiction)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.execute("INSERT INTO articles_fts(articles_fts) VALUES('rebuild');")
        return len(rows)

    def _load_dense_index(self) -> bool:
        """Load packed float32 Swiss Fedlex vectors (~8.7 MB) from cache if available."""
        if self._vec_matrix is not None:
            return len(self._vec_keys) > 0
        if DEFAULT_SWISS_NPZ.exists():
            try:
                npz = np.load(DEFAULT_SWISS_NPZ, allow_pickle=False)
                mat = npz["vectors"]
                keys = [(str(c), str(a)) for c, a in zip(npz["codes"], npz["articles"])]
                self._vec_matrix = mat
                self._vec_keys = keys
                return True
            except Exception:
                pass
        if not DEFAULT_SWISS_EMBED_CACHE.exists():
            self._vec_matrix = np.zeros((0, 0), dtype=np.float32)
            self._vec_keys = []
            return False

        embed_model = os.environ.get("LDA_EMBED_MODEL", "nomic-embed-text-v2-moe")
        cache: Dict[str, List[float]] = {}
        with open(DEFAULT_SWISS_EMBED_CACHE, "r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if "sha" in row and "vec" in row:
                        cache[row["sha"]] = row["vec"]
                except Exception:
                    continue

        with self._connect() as conn:
            db_rows = conn.execute("SELECT code, article, text FROM articles WHERE jurisdiction = 'CH'").fetchall()

        vecs: List[List[float]] = []
        keys: List[Tuple[str, str]] = []
        for r in db_rows:
            head = r["text"][:500]
            sha = hashlib.sha1(f"{embed_model}|{head}".encode("utf-8")).hexdigest()
            v = cache.get(sha)
            if v:
                vecs.append(v)
                keys.append((r["code"], r["article"]))

        if not vecs:
            self._vec_matrix = np.zeros((0, 0), dtype=np.float32)
            self._vec_keys = []
            return False

        mat = np.asarray(vecs, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        mat = mat / norms
        self._vec_matrix = mat
        self._vec_keys = keys
        try:
            np.savez_compressed(
                DEFAULT_SWISS_NPZ,
                vectors=mat,
                codes=np.asarray([k[0] for k in keys]),
                articles=np.asarray([k[1] for k in keys]),
            )
        except Exception:
            pass
        return True

    def _dense_search(
        self, query: str, limit: int = 8, codes: Optional[List[str]] = None
    ) -> List[Tuple[str, str, float]]:
        if not self._load_dense_index():
            return []
        try:
            from ollama import Client as OllamaClient

            host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
            embed_model = os.environ.get("LDA_EMBED_MODEL", "nomic-embed-text-v2-moe")
            client = OllamaClient(host=host, timeout=4.0)
            q_vec = np.asarray(
                client.embeddings(model=embed_model, prompt=query[:600])["embedding"],
                dtype=np.float32,
            )
            q_norm = np.linalg.norm(q_vec)
            if q_norm == 0 or q_vec.shape[0] != self._vec_matrix.shape[1]:
                return []
            q_vec = q_vec / q_norm
        except Exception:
            return []

        with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
            scores = self._vec_matrix @ q_vec
        scores = np.nan_to_num(scores, nan=0.0, posinf=1.0, neginf=-1.0)
        allowed = {canon_code(c) for c in codes} if codes else None
        top_idx = np.argsort(-scores)[: max(limit * 4, 24)]
        out: List[Tuple[str, str, float]] = []
        for idx in top_idx:
            c, a = self._vec_keys[int(idx)]
            if allowed and c not in allowed:
                continue
            out.append((c, a, float(scores[int(idx)])))
            if len(out) >= limit:
                break
        return out

    def get_article(self, code: str, article: str) -> Optional[Dict[str, Any]]:
        cc = canon_code(code)
        art = normalize_article(article)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM articles WHERE code = ? AND article = ? LIMIT 1",
                (cc, art),
            ).fetchone()
            return dict(row) if row else None

    def search(
        self,
        query: str,
        limit: int = 8,
        codes: Optional[List[str]] = None,
        use_dense: bool = True,
    ) -> List[Dict[str, Any]]:
        tokens = [t for t in re.findall(r"[A-Za-zÀ-ÿ0-9]{2,}", query or "")][:12]
        bm25_rows: List[Dict[str, Any]] = []
        if tokens:
            fts_query = " OR ".join(f'"{t}"' for t in tokens)
            sql = """
                SELECT a.*, bm25(articles_fts, 1.0, 1.0, 2.0, 4.0, 1.0) AS rank
                FROM articles_fts f
                JOIN articles a ON a.id = f.rowid
                WHERE articles_fts MATCH ?
            """
            params: List[Any] = [fts_query]
            if codes:
                canon = [canon_code(c) for c in codes]
                placeholders = ",".join("?" for _ in canon)
                sql += f" AND a.code IN ({placeholders})"
                params.extend(canon)
            sql += " ORDER BY rank LIMIT ?"
            params.append(max(limit * 2, 12))
            with self._connect() as conn:
                bm25_rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        dense_hits = self._dense_search(query, limit=limit * 2, codes=codes) if use_dense else []
        if not dense_hits:
            return bm25_rows[:limit]

        # Reciprocal Rank Fusion (RRF)
        rrf: Dict[Tuple[str, str], float] = {}
        row_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for rank, row in enumerate(bm25_rows, 1):
            k = (row["code"], row["article"])
            rrf[k] = rrf.get(k, 0.0) + 1.0 / (40 + rank)
            row_map[k] = row
        for rank, (c, a, _score) in enumerate(dense_hits, 1):
            k = (c, a)
            rrf[k] = rrf.get(k, 0.0) + 1.0 / (40 + rank)
            if k not in row_map:
                fetched = self.get_article(c, a)
                if fetched:
                    row_map[k] = fetched

        ranked = sorted(rrf.items(), key=lambda kv: -kv[1])
        return [row_map[k] for k, _ in ranked if k in row_map][:limit]

    def retrieve_for_contract(
        self,
        text: str,
        limit: int = 12,
        codes: Optional[List[str]] = None,
        use_dense: bool = True,
    ) -> List[Dict[str, Any]]:
        """Retrieve exact cited articles + concept-expanded + hybrid matches for a contract."""
        if codes is not None and len(codes) == 0:
            return []
        allowed = {canon_code(c) for c in codes} if codes else None
        out: List[Dict[str, Any]] = []
        seen = set()

        # 1. Exact cited statutes (recall = 1.0 when cited in contract)
        for code, art in extract_cited_articles(text):
            if allowed and code not in allowed:
                continue
            row = self.get_article(code, art)
            if row and (row["code"], row["article"]) not in seen:
                seen.add((row["code"], row["article"]))
                row["retrieval_source"] = "cited"
                out.append(row)

        # 2. Concept-rule expanded queries
        head = (text or "")[:8000]
        for pat, q in _CONCEPT_RULES:
            if len(out) >= limit:
                break
            if re.search(pat, head, re.I):
                for row in self.search(q, limit=3, codes=codes, use_dense=use_dense):
                    key = (row["code"], row["article"])
                    if key not in seen:
                        seen.add(key)
                        row["retrieval_source"] = "concept"
                        out.append(row)
                        if len(out) >= limit:
                            break

        # 3. Direct hybrid query on document head
        if len(out) < limit:
            for row in self.search(head[:1200], limit=limit, codes=codes, use_dense=use_dense):
                key = (row["code"], row["article"])
                if key not in seen:
                    seen.add(key)
                    row["retrieval_source"] = "hybrid"
                    out.append(row)
                    if len(out) >= limit:
                        break
        return out[:limit]

    def stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT code, short_code, rs_number, version_date, COUNT(*) AS n "
                "FROM articles GROUP BY code ORDER BY n DESC"
            ).fetchall()
            return {
                "total": sum(r["n"] for r in rows),
                "codes": [dict(r) for r in rows],
            }
