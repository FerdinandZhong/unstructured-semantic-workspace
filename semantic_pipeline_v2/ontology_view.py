"""The given ontology as the Ontology tab of step 2 reads it (GET /api/ontology). Read-only: the ontology and its model
mapping are a given input, never changed in this application."""
import re


def ontology_view(found):
    """Entity types with identity, own relationships and the model fields the mapping binds; an empty state for None."""
    if found is None:
        return {"empty": True, "entities": []}
    entities = []
    for c in found.ontology.get("ontology") or []:
        name = c.get("concept")
        if c.get("type") != "EntityType" or name not in found.entities:
            continue
        bound = found.bound.get(name) or {}
        rels = []
        for r in c.get("relationships") or []:
            target = ((r.get("roles") or [{}])[0]).get("concept")
            rels.append({"name": r["name"], "target": target, "entity": target in found.entities,
                         "multiplicity": r.get("multiplicity"), "description": r.get("description"),
                         "sentence": re.sub(r"[{}]", "", (r.get("verbalizes") or [""])[0]) or None,
                         "fields": list(dict.fromkeys((bound.get("rels") or {}).get(r["name"]) or []))})
        entities.append({"name": name, "description": c.get("description"), "identity": list(c.get("identify_by") or []),
                         "extends": list(c.get("extends") or []), "relationships": rels,
                         "tables": list(dict.fromkeys(f.split(".", 1)[0] for f in bound.get("identity") or []))})
    return {"empty": False, "name": found.ontology.get("name"), "version": str(found.ontology.get("version") or ""),
            "entities": entities}


NO_COUNTS = {"givenEntityTypes": 0, "addedEntityTypes": 0, "addedLinks": 0, "statedLinks": 0, "structureLinks": 0,
             "addedValueTypes": 0}


def catalog_ontology_view(stored, visible, whole):
    """The ontology of one catalog version as the Concepts page reads it (GET /api/catalog-ontology): every element marked
    given or added; an added element with the concepts it came from, a link with its evidence and whether documents state
    it (`stated`) or it is structure. `stored`: the stored document or None. `visible`: {concept id: concept} the account
    may read, each with `evidenceDetail`. `whole`: the account may read every source. An added element whose every concept
    is withheld is left out, and so is a link to one that is left out; with no concept at all it is shown only to an
    account that may read everything."""
    out = {"status": "none", "reasons": [], "entityTypes": [], "valueTypes": [], "counts": dict(NO_COUNTS)}
    if stored is None:
        return out
    if not stored.get("ontology"):   # a build that gave no ontology says why
        return {**out, "status": stored.get("status") or "none", "reasons": list(stored.get("errors") or []) or (
            [stored["reason"]] if stored.get("reason") else [])}
    onto = (stored["ontology"] or {}).get("ontology") or []
    added = {a["element"]: a for a in (stored.get("evidence_mapping") or {}).get("added_elements") or []}

    def shown(ids):
        return bool(set(ids) & set(visible)) if ids else whole

    gone = {c["concept"] for c in onto if c["concept"] in added and not shown(added[c["concept"]]["concepts"])}
    counts = dict(NO_COUNTS)
    for c in onto:
        name = c["concept"]
        if name in gone:
            continue
        mark = "added" if name in added else "given"
        if c.get("type") == "ValueType":
            out["valueTypes"].append({"name": name, "mark": mark, "concepts": [i for i in added[name]["concepts"] if i in visible] if mark == "added" else []})
            counts["addedValueTypes"] += mark == "added"
            continue
        own = added[name]["concepts"] if mark == "added" else []
        rels = []
        for r in c.get("relationships") or []:
            key, target = f"{name}.{r['name']}", ((r.get("roles") or [{}])[0]).get("concept")
            if key in added:
                ids = added[key]["concepts"] or own
                if not shown(ids) or target in gone:
                    continue
                passages = set(added[key].get("passages") or [])
                ids = [i for i in added[key]["concepts"] if i in visible]
                rels.append({"name": r["name"], "target": target, "mark": "added", "basis": added[key].get("mark"),
                             "concepts": ids, "description": r.get("description"),
                             "evidence": [{"conceptId": i, **e} for i in ids for e in visible[i].get("evidenceDetail") or []
                                          if not passages or e["chunkId"] in passages]})
                counts["statedLinks" if added[key].get("mark") == "stated" else "structureLinks"] += 1
                counts["addedLinks"] += 1
            else:
                rels.append({"name": r["name"], "target": target, "mark": "given", "basis": None, "concepts": [],
                             "evidence": [], "description": r.get("description")})
        out["entityTypes"].append({"name": name, "mark": mark, "description": c.get("description"),
                                   "identity": list(c.get("identify_by") or []), "extends": list(c.get("extends") or []),
                                   "concepts": [i for i in own if i in visible], "relationships": rels})
        counts["addedEntityTypes" if mark == "added" else "givenEntityTypes"] += 1
    entity_names = {e["name"] for e in out["entityTypes"]}
    for e in out["entityTypes"]:
        for r in e["relationships"]:
            r["entity"] = r["target"] in entity_names
    out.update(status="accepted", counts=counts)
    return out


FILES = {"ontology": ("ontology", "_ontology.yaml"), "model-mapping": ("model_mapping", "_model.mapping.yaml"),
         "evidence-mapping": ("evidence_mapping", "_evidence.mapping.yaml")}
