"""结构草案、实例归纳和独立剖析。教学审核仅在本地演示目录生效。"""
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, OWL, RDF, RDFS, SH, XSD
from semantica.kg import RelationalSchemaMapper
from semantica.ontology import OntologyEngine, SHACLGenerator, bootstrap_schema

COURSE = Path.home() / "github_repo/benti/semantica-imaging"
I = Namespace("https://example.org/imaging/ontology/")
D = Namespace("https://example.org/imaging/data/")
REG = "ods_dp_registration_info"

# 人工语义绑定。指向 mapping.sql 投影之前的物理列，含合成标识涉及的表。
SOURCES = {
    "Hospital": (REG, dict(hospitalName="organ_name", fixedProviderCode="fix_organ_code")),
    "Patient": (REG, {}),
    "Visit": (REG, dict(visitNumber="mdtrt_sn", registrationNumber="reg_id",
                        department="reg_dept_name", cancelled="back_mark")),
    "Application": ("dwd_dp_apply_info", dict(requestNumber="rpt_no", applicationId="exam_id",
                                            applyingDoctorCode="app_doc_med_no")),
    "Study": ("dwd_dp_study_info", dict(imagingSystem="system_id", risNumber="ris_study_id",
              modality="chk_modality", examName="proj_name", examPartCode="exam_part",
              deviceCode="dev_code", imageTotal="img_count")),
    "Report": ("dwd_dp_report_info", dict(resultId="result_id", reportingDoctorCode="rpt_doc_med_no",
               reportStatus="rpt_status", secondReviewTime="rv2_dt", criticalFlag="if_critical")),
    "Series": ("dwd_dp_series_info", dict(seriesNumber="pacs_series_id", imageCount="image_count")),
    "StoredImage": ("dwd_dp_oss_image_info", dict(instanceIndex="instance_num", objectBytes="object_size")),
    "Settlement": ("ods_dp_settlement_info_duplicate", dict(localNumber="setl_hos_id",
                   billingSystem="data_source", reversalFlag="refd_setl_flag", insured="med_pay_flag",
                   totalFen="medfee_sumamt", lineCount="detail_num", recordedAt="rcd_dt")),
    "FeeLine": ("ods_dp_settlement_detail_duplicate", dict(feeSerial="feedetl_sn", feeItem="hilist_name",
                quantity="cnt", priceFen="pric", lineFen="det_item_fee_sumamt")),
    "Refund": ("ods_dp_settlement_refund_duplicate", {}),
}
LINKS = {
    "registeredAt": ("Patient", "organ_code", "Hospital"),
    "forPatient": ("Visit", "empi", "Patient"),
    "inVisit": ("Application", "visit_number", "Visit"),
    "requestsStudy": ("Application", "link_id", "Study"),
    "reportsStudy": ("Report", "link_id", "Study"),
    "seriesOf": ("Series", "link_id", "Study"),
    "storedIn": ("StoredImage", "series_key", "Series"),
    "settlesVisit": ("Settlement", "visit_number", "Visit"),
    "billedOn": ("FeeLine", "setl_hos_id", "Settlement"),
    "forApplication": ("FeeLine", "rpt_no", "Application"),
    "reversesLine": ("FeeLine", "init_feedetl_sn", "FeeLine"),
    "original": ("Refund", "init_setl_hos_id", "Settlement"),
    "reversal": ("Refund", "setl_hos_id", "Settlement"),
}


def structure(schema):
    """只使用 DBIngestor 元数据与人工绑定，不读实例。逻辑键为投影的 key。"""
    tables = {t["name"]: t for t in schema["tables"]}
    classes, props = {}, {}
    for kind, (source, fields) in SOURCES.items():
        table = tables[source]
        classes[kind] = dict(source=source, physical_pk=table["primary_keys"], projection_pk="key")
        columns = {c["name"]: c for c in table["columns"]}
        for name, field in fields.items():
            col = columns[field]
            sql_type = str(col["type"]).upper()
            # mapping.sql 已将金额转分、张数转整数，时间投影成文本。数量仍按源列精度起草。
            if name.endswith("Fen") or name in {"imageCount", "imageTotal"} or "INT" in sql_type:
                datatype = "integer"
            elif sql_type.startswith(("DECIMAL", "NUMERIC")):
                datatype = "decimal"
            else:
                datatype = "string"
            props[name] = dict(domain=kind, range=datatype, type="data", field=field,
                               sql_type=sql_type, nullable=col["nullable"])
    for name, (kind, field, target) in LINKS.items():
        source = classes[kind]["source"]
        column = next(c for c in tables[source]["columns"] if c["name"] == field)
        matches = [fk["constrained_columns"] for fk in schema["foreign_keys"]
                   if fk.get("table") == source and fk["referred_table"] == classes[target]["source"]
                   and field in fk["constrained_columns"]]
        props[name] = dict(domain=kind, range=target, type="object", field=field,
                           nullable=column["nullable"], physical_fk_columns=matches)
    return dict(version="0.1", classes=classes, properties=props)


def _turtle(draft):
    g = Graph()
    g.add((I[""], RDF.type, OWL.Ontology))
    g.add((I[""], OWL.versionInfo, Literal(draft["version"])))
    for kind in draft["classes"]:
        g.add((I[kind], RDF.type, OWL.Class))
    for name, p in draft["properties"].items():
        obj = p["type"] == "object"
        g.add((I[name], RDF.type, OWL.ObjectProperty if obj else OWL.DatatypeProperty))
        g.add((I[name], RDFS.domain, I[p["domain"]]))
        g.add((I[name], RDFS.range, (I if obj else XSD)[p["range"]]))
    return g.serialize(format="turtle")


def _map(tables, definition):
    entities = {kind: {"type": kind, "pk": "key"} for kind in definition["classes"]}
    links = [dict(table=p["domain"], column=k+"_key", predicate=k, references=(p["range"], "key"))
             for k, p in definition["properties"].items() if p["type"] == "object"]
    if entities.keys() != tables.keys():
        raise ValueError("缺少投影时不能用空样本替代")
    kg = RelationalSchemaMapper(entities, links).map(tables, source="imaging")
    ids = {e["id"] for e in kg["entities"]}
    if len(ids) != sum(map(len, tables.values())):
        raise ValueError("投影 key 重复或缺失")
    return kg


def profile(tables):
    """统计独立于本体归纳，观测都作为待审核建议。"""
    fields = {}
    for kind, rows in tables.items():
        for name in sorted(rows[0] if rows else []):
            values = Counter(r[name] for r in rows)
            missing = values.pop(None, 0)
            fields[f"{kind}.{name}"] = dict(nulls=missing, null_rate=missing/len(rows), distinct=len(values))
    lines = tables["FeeLine"]
    amounts = defaultdict(list)
    prices = defaultdict(set)
    bill_applications = Counter()
    for row in lines:
        amounts[row["billedOn_key"]].append(row["lineFen"])
        prices[row["billedOn_key"], row["feeItem"]].add(row["priceFen"])
        bill_applications[row["billedOn_key"], row["forApplication_key"]] += 1
    requests = Counter(r["requestNumber"] for r in tables["Application"])
    mismatch = []
    for bill in tables["Settlement"]:
        values = amounts[bill["key"]]
        if len(values) != bill["lineCount"] or None in values or sum(values) != bill["totalFen"]:
            mismatch.append(bill["key"])
    invalid = [r["key"] for r in lines if None in (r["quantity"], r["priceFen"], r["lineFen"])
               or r["quantity"] * r["priceFen"] != r["lineFen"]]
    return dict(rows={k: len(v) for k, v in tables.items()}, fields=fields,
                modality=dict(Counter(r["modality"] for r in tables["Study"])),
                critical=dict(Counter(str(r["criticalFlag"]) for r in tables["Report"])),
                zero_price_lines=sum(r["priceFen"] == 0 for r in lines),
                negative_quantities=sum(r["quantity"] < 0 for r in lines if r["quantity"] is not None),
                repeated_request_numbers=sum(n > 1 for n in requests.values()),
                same_bill_application_multi_line=sum(n > 1 for n in bill_applications.values()),
                same_bill_item_multiple_prices=sum(len(p) > 1 for p in prices.values()),
                bill_count_or_total_errors=mismatch, line_amount_errors=invalid)


def _compare(draft, candidate):
    names = {c["name"]: c["metadata"]["inferred_from"] for c in candidate["classes"]}
    props = {p["name"]: p for p in candidate["properties"]}
    expected = draft["properties"]
    changes = {}
    for name in props.keys() & expected.keys():
        p = props[name]
        domain = [names.get(k, k) for k in p["domain"]]
        target = p["range"]
        ranges = [target.removeprefix("xsd:")] if isinstance(target, str) else [names.get(k, k) for k in target]
        if domain != [expected[name]["domain"]] or ranges != [expected[name]["range"]]:
            changes[name] = dict(structure=[expected[name]["domain"], expected[name]["range"]],
                                 instance=[domain, ranges])
    return dict(aliases={k: v for k, v in names.items() if k != v},
                protected_classes=sorted(draft["classes"].keys() - set(names.values())),
                protected_properties=sorted(expected.keys() - props.keys()),
                proposed_properties=sorted(props.keys() - expected.keys()), changes=changes)


def _demo_release(draft):
    """演示决定为保留第二讲核心，不自动接纳样本归纳出的命名或类型变化。"""
    g = Graph().parse(COURSE / "imaging.ttl")

    def local(term):
        return str(term).removeprefix(str(I)).removeprefix(str(XSD))

    classes = {local(c) for c in g.subjects(RDF.type, OWL.Class)}
    props = {}
    for kind, category in (("object", OWL.ObjectProperty), ("data", OWL.DatatypeProperty)):
        for field in g.subjects(RDF.type, category):
            name = local(field)
            domain, = g.objects(field, RDFS.domain)
            target, = g.objects(field, RDFS.range)
            props[name] = dict(type=kind, domain=local(domain), range=local(target),
                               cardinality={"min": int(name not in {"reversesLine", "secondReviewTime"}), "max": 1})
    if classes != draft["classes"].keys() or props.keys() != draft["properties"].keys():
        raise ValueError("课程基线与结构映射冲突，需审核")
    for name, p in props.items():
        raw = draft["properties"][name]
        if p["domain"] != raw["domain"] or (p["type"] == "object" and p["range"] != raw["range"]):
            raise ValueError(f"关系端点冲突 {name}")
    release = dict(version="1.0-demo", base_version=str(g.value(I[""], OWL.versionInfo)),
                   classes=draft["classes"], properties=props)
    # 保留课程的中文标签和口径注释。
    g.set((I[""], OWL.versionInfo, Literal(release["version"])))
    return release, g


def _validate(kg, release):
    props = release["properties"]
    definition = dict(classes=[dict(name=k) for k in release["classes"]],
                      properties=[dict(name=k, **v) for k, v in props.items()])
    generator = SHACLGenerator(base_uri="https://example.org/imaging/shapes/", target_namespace=str(I),
                               quality_tier="strict")
    shapes = Graph().parse(data=generator.serialize(generator.generate(definition)), format="turtle")
    for field in ("priceFen", "imageTotal", "imageCount", "objectBytes", "lineCount"):
        shape, = shapes.subjects(SH.path, I[field])
        shapes.add((shape, SH.minInclusive, Literal(0 if field == "priceFen" else 1)))
    shapes.parse(COURSE / "rules.ttl")
    graph = Graph()
    nodes = {e["id"]: D[e["type"]+"/"+quote(e["id"].split(":", 1)[1], safe="")] for e in kg["entities"]}
    for e in kg["entities"]:
        node = nodes[e["id"]]
        graph.add((node, RDF.type, I[e["type"]]))
        for field, value in e.items():
            if field in props and props[field]["type"] == "data" and value is not None:
                # OWL RL 的 hasValue 和 someValuesFrom 需要显式的 xsd:string。
                graph.add((node, I[field], Literal(value, datatype=XSD.string if isinstance(value, str) else None)))
    for edge in kg["relationships"]:
        target = nodes.get(edge["target"]) or D["unresolved/"+quote(edge["target"], safe="")]
        graph.add((nodes[edge["source"]], I[edge["type"]], target))
    report = OntologyEngine().validate_graph(graph, shacl=shapes.serialize(format="turtle"))
    return graph, shapes, dict(conforms=report.conforms, triples=len(graph),
                               violations=[v.to_dict() for v in report.violations])


def run(tables, schema, *, approve_demo=False, output_dir=None):
    draft = structure(schema)
    kg = _map(tables, draft)
    sample = bootstrap_schema(**kg, min_occurrences=2, base_uri="https://example.org/imaging/draft/")
    result = dict(structure=draft, profile=profile(tables), candidate=sample["ontology"],
                  diff=_compare(draft, sample["ontology"]), entities=len(kg["entities"]),
                  relationships=len(kg["relationships"]), review="pending", validation=None, ready=False)
    if output_dir:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "structure-v0.1.ttl").write_text(_turtle(draft))
        (out / "candidate.ttl").write_text(sample["ttl"])
    if not approve_demo:
        return result
    release, formal = _demo_release(draft)
    graph, shapes, validation = _validate(_map(tables, release), release)
    ready = validation["conforms"] and not (result["profile"]["bill_count_or_total_errors"]
                                           or result["profile"]["line_amount_errors"])
    result.update(review="demo_only_keep_course_" + release["base_version"], release=release,
                  validation=validation, ready=ready)
    if output_dir:
        formal.serialize(out / "demo-v1.0.ttl", format="turtle")
        shapes.serialize(out / "constraints.ttl", format="turtle")
        graph.serialize(out / ("validated.ttl" if ready else "quarantine.ttl"), format="turtle")
    return result
