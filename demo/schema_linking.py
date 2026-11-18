"""
Schema Linking / Retrieval (Kap. 4.1).

Ziel: Statt das komplette Schema S_full (13 Tabellen) in den Prompt zu schreiben,
wird ein kleiner, relevanter Teilgraph S_sub gebildet:

    S_sub = TopK( sim(Frage, Tabelle_i) )  ∪  PruneRel(S_full)

  * sim(): Relevanz-Score jeder Tabelle fuer die Frage. Hier ein gewichtetes
    TF-IDF-Matching ueber Tabellenname, Spaltennamen, Beschreibungen und
    Synonyme aus dem Semantic Layer. In Produktivsystemen steht an dieser
    Stelle eine Vektorsuche mit Embeddings; die Schnittstelle ist dieselbe
    (`rank_tables` austauschen).
  * Semantic-Layer-Boost: Erkennt die Frage eine definierte Kennzahl
    ("Umsatz") oder Dimension ("Region"), werden deren Tabellen fest
    aufgenommen.
  * PruneRel: Ergaenzt fehlende Zwischentabellen auf dem kuerzesten Join-Pfad
    im Fremdschluessel-Graphen (z. B. customers, wenn nach Umsatz je Region
    gefragt wird, obwohl "Kunde" nicht in der Frage vorkommt).
"""
import math
import re
from collections import deque

STOPWORDS = set("""
der die das den dem des ein eine einer eines einem einen und oder aber in im ins an am auf aus bei mit nach
von vom zu zum zur fuer für ueber über unter pro je wie was wer wo welche welcher welches welchen wieviel wieviele
viele viel ist sind war waren wird werden hat haben hatte mir mich uns zeig zeige zeigen gib gibt liste
bitte alle allen aller jeweils sowie nur noch auch es sich man nicht kein keine the of for by per show me what
how many much list top letzte letzten letztes erste ersten diese dieser dieses dies im vergleich
""".split())


def normalize(text: str) -> str:
    t = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return t


def tokenize(text: str) -> list:
    toks = re.split(r"[^a-z0-9]+", normalize(text))
    return [t for t in toks if len(t) > 1 and t not in STOPWORDS]


def _match(q: str, d: str) -> float:
    """1.0 = exakt, 0.7 = gemeinsamer Wortstamm (grobe Stammformreduktion fuer Deutsch)."""
    if q == d:
        return 1.0
    if len(q) >= 4 and len(d) >= 4:
        k = min(len(q), len(d), 6)
        if k >= 4 and q[:k] == d[:k] and abs(len(q) - len(d)) <= 3:
            return 0.7
        if len(d) >= 5 and d in q:   # Kompositum: "kundenumsatz" enthaelt "umsatz"
            return 0.6
    return 0.0


def _sem_match(token: str, syn: str) -> bool:
    """Strengeres Matching fuer Kennzahlen/Dimensionen: Flexion und Komposita, aber kein loser Wortstamm."""
    if token == syn:
        return True
    if len(syn) >= 4 and token.startswith(syn):            # umsatz -> umsatzes, kunde -> kunden
        return True
    if len(syn) >= 5 and syn in token:                     # kundenumsatz, umsatzentwicklung
        return True
    return len(token) >= 5 and syn.startswith(token) and len(syn) - len(token) <= 2   # kunden -> kunde(n)


class SchemaIndex:
    def __init__(self, db, semantic: dict):
        """db: GuardedDatabase (liefert Tabellen, Spalten, FKs, Beispielwerte)."""
        self.db = db
        self.sem = semantic
        self.tables = db.table_names()
        self.docs = {}       # table -> list[(term, weight)]
        self.graph = {t: set() for t in self.tables}
        self.join_conds = {}
        for t in self.tables:
            meta = semantic.get("tables", {}).get(t, {})
            terms = [(x, 3.0) for x in tokenize(t.replace("_", " "))]
            terms += [(x, 3.0) for s in meta.get("synonyms", []) for x in tokenize(s)]
            terms += [(x, 1.0) for x in tokenize(meta.get("description", ""))]
            for col in db.columns(t):
                terms += [(x, 1.5) for x in tokenize(col["name"].replace("_", " "))]
                terms += [(x, 0.8) for x in tokenize(meta.get("columns", {}).get(col["name"], ""))]
            self.docs[t] = terms
            for fk in db.foreign_keys(t):
                r = fk["ref_table"]
                if r in self.graph:
                    self.graph[t].add(r)
                    self.graph[r].add(t)
                    cond = f"{t}.{fk['column']} = {r}.{fk['ref_column']}"
                    self.join_conds[frozenset((t, r))] = cond
        # IDF je Term ueber alle Tabellen
        df = {}
        for terms in self.docs.values():
            for term in {x for x, _ in terms}:
                df[term] = df.get(term, 0) + 1
        n = len(self.tables)
        self.idf = {term: math.log(1 + n / c) for term, c in df.items()}

    # -- Semantic Layer: Kennzahlen/Dimensionen in der Frage erkennen ---------
    def match_semantics(self, question: str) -> dict:
        qn = " " + " ".join(re.split(r"[^a-z0-9]+", normalize(question))) + " "
        qtok = tokenize(question)

        def hit(syns):
            for s in syns:
                sn = " ".join(re.split(r"[^a-z0-9]+", normalize(s))).strip()
                if not sn:
                    continue
                if f" {sn} " in qn:
                    return True
                if " " not in sn and any(_sem_match(t, sn) for t in qtok):
                    return True
            return False

        metrics = [k for k, m in self.sem.get("metrics", {}).items() if hit([k] + m.get("synonyms", []))]
        dims = [k for k, d in self.sem.get("dimensions", {}).items() if hit([k] + d.get("synonyms", []))]
        # "Kunden" ist sowohl Kennzahl (Anzahl) als auch Dimension; Dimension nur, wenn 'pro/je/nach/top/beste' davor
        if "anzahl_kunden" in metrics and "kunde" in dims:
            if re.search(r"(anzahl|wie ?viele)\s+(\w+\s+)?kunden", qn):
                dims.remove("kunde")
            else:
                metrics.remove("anzahl_kunden")
        return {"metrics": metrics, "dimensions": dims}

    # -- TopK --------------------------------------------------------------
    def rank_tables(self, question: str) -> list:
        qtok = tokenize(question)
        scores = []
        for t, terms in self.docs.items():
            s = 0.0
            for q in qtok:
                best = 0.0
                for term, w in terms:
                    m = _match(q, term)
                    if m:
                        best = max(best, m * w * self.idf.get(term, 1.0))
                s += best
            scores.append((t, round(s, 2)))
        return sorted(scores, key=lambda x: -x[1])

    # -- PruneRel: kuerzeste Join-Pfade ergaenzen ---------------------------
    def _path(self, a: str, b: str) -> list:
        prev, dq = {a: None}, deque([a])
        while dq:
            x = dq.popleft()
            if x == b:
                break
            for y in sorted(self.graph[x]):
                if y not in prev:
                    prev[y] = x
                    dq.append(y)
        if b not in prev:
            return []
        path, x = [], b
        while x is not None:
            path.append(x)
            x = prev[x]
        return path[::-1]
