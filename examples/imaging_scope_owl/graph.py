"""重读修正版全库。复用第二讲 SQL 投影，不把患者、医生或病历文本写入图。"""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, RDF, XSD

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "github_repo/benti"
DB = ROOT / "imaging-cloud/imaging.sqlite"
COURSE = ROOT / "semantica-imaging"
OWL_FILE = COURSE / "imaging.ttl"
I = Namespace("https://example.org/imaging/ontology/")
D = Namespace("https://example.org/imaging/data/")
A = Namespace("https://example.org/imaging/audit/")


def save(name, data):
    (HERE / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def iri(entity_id):
    kind, key = entity_id.split(":", 1)
    return D[kind + "/" + quote(key, safe="")]


def load():
    from semantica.kg import RelationalSchemaMapper
    from semantica.semantic_extract import ExtractionSchema
    schema = ExtractionSchema.from_owl(str(OWL_FILE))
    classes = ["Refund", "Settlement", "FeeLine", "Application", "Study", "Report", "Series", "StoredImage"]
    tables = {k: {"type": k, "pk": "key"} for k in classes}
    links = []
    for name, spec in schema.predicates.items():
        src, = spec.domain
        dst, = spec.range
        if src in tables and dst in tables:
            links.append(dict(table=src, column=name+"_key", predicate=name, references=(dst, "key")))
    mapping = (COURSE / "mapping.sql").read_text()
    projections = dict(re.findall(r"-- @(\w+)\n(.*?);", mapping, re.S))
    rows = {}
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        counts = dict(db.execute("SELECT type,count(*) FROM sqlite_schema WHERE type IN ('table','view') "
                                 "AND name NOT LIKE 'sqlite_%' GROUP BY type"))
        assert counts == {"table": 10, "view": 6}
        for kind in classes:
            fields = ["key"] + [f["column"] for f in links if f["table"] == kind]
            if kind == "Report":
                fields.append("secondReviewTime")
            sql = f"SELECT {', '.join(fields)} FROM ({projections[kind]})"
            rows[kind] = [dict(r) for r in db.execute(sql)]
    mapper = RelationalSchemaMapper(entity_tables=tables, foreign_keys=links)
    kg = mapper.map(rows, source="imaging")
    graph = Graph()
    for e in kg["entities"]:
        node = iri(e["id"])
        graph.add((node, RDF.type, I[e["type"]]))
        if e.get("secondReviewTime"):
            graph.add((node, I.secondReviewTime, Literal(e["secondReviewTime"], datatype=XSD.string)))
    for edge in kg["relationships"]:
        graph.add((iri(edge["source"]), I[edge["type"]], iri(edge["target"])))
    assert len(kg["entities"]) == sum(map(len, rows.values()))
    info = dict(database=counts, sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (DB, OWL_FILE, COURSE / "mapping.sql")}, projections={k: len(v) for k,v in rows.items()},
                foreign_keys=links, entities=len(kg["entities"]), edges=len(kg["relationships"]), triples=len(graph))
    print(info["projections"], info["entities"], info["edges"], len(graph), flush=True)
    save("mapping.json", info)
    return graph
