#!/usr/bin/env python3
import json, pathlib, re, datetime
from content_readiness import answer_eligible, summarize
from status_normalization import status_of
from reconciliation_inputs import identity_reference
ROOT=pathlib.Path(__file__).resolve().parents[1]
items=sorted((ROOT/"data/items").glob("*.json"))
batches=sorted((ROOT/"data/staging/batches").glob("*.json"))
manifests=sorted((ROOT/"data/staging/manifests").glob("*.json"))
# Ordered highest-to-lowest so reconciliation and serialized metrics are
# deterministic across Python processes (a set's iteration order is randomized).
PIPE=("Verified","Linked","Parsed","Indexed","Discovered")
def manifestation_url(record, provenance):
    # A bibliography may cite the translation page as evidence for identifying
    # the original. Its citation is not the URL or AID of the original.
    if record.get("type") == "bibliographic_identity_only":
        return record.get("source_url")
    return record.get("source_url") or (provenance.get("source_url") if isinstance(provenance,dict) else None)

def identity_keys(d):
    if not isinstance(d,dict): return []
    out=[]
    loc=d.get("locator") or {}
    prov=d.get("provenance") or {}
    url=manifestation_url(d,prov)
    aid=d.get("aid") or (loc.get("aid") if isinstance(loc,dict) else None)
    if not aid and url:
        match=re.search(r"/aid/(\d+)(?:/|$)",str(url))
        if match: aid=match.group(1)
    component=d.get("document_component_id") or d.get("source_component_id")
    suffix=("#component:"+str(component)) if component else ""
    if aid: out.append("aid:"+str(aid)+suffix)
    if url: out.append("url:"+str(url)+suffix)
    if d.get("staging_stable_key"): out.append(str(d["staging_stable_key"]))
    if d.get("id"): out.append("id:"+str(d["id"]))
    return list(dict.fromkeys(out))

def is_source_record(d):
    # Nested provenance/access/taxonomy dictionaries and review/audit rows are not
    # canonical source identities. In particular, source_body_review entries can
    # repeat an AID and URL for an existing item; indexing them as a second record
    # creates false canonical_identity_collisions and duplicate search candidates.
    if not isinstance(d,dict): return False
    audit_row = (
        str(d.get("action") or "").startswith("enriched_existing_identity")
        or d.get("existing_identity") is True
        # A recorded redirect is not the body of a separately indexed item.
        or (d.get("redirected_to_canonical") is True and d.get("canonical_aid") and d.get("relationship") == "same_evidence_family")
        or d.get("body_text_inspected") is True
        or d.get("inspected_original_language_body") is True
        or ("reason" in d and "handling" in d and "aid" in d)
        or ("canonical_file" in d and "propositions_added" in d and "total_propositions_after" in d)
        or ("identity_key" in d and "canonical_records_found" in d)
    )
    if audit_row: return False
    markers=("id","aid","title","summary_researcher","pipeline_status","source_class","response_propositions")
    return any(d.get(k) not in (None,"",[]) for k in markers) or isinstance(d.get("locator"),dict)

def stable_key(d):
    ks=identity_keys(d)
    return ks[0] if ks else None
seen={}; evidence_files=0
for fp in items:
    try: obj=json.loads(fp.read_text(encoding="utf-8"))
    except Exception: continue
    if "evidence-family" in fp.name or (isinstance(obj,dict) and str(obj.get("type","")).lower()=="evidencefamily"):
        evidence_files+=1; continue
    stack=[obj]
    while stack:
        x=stack.pop()
        if isinstance(x,dict):
            if is_source_record(x):
                st=status_of(x); key=stable_key(x)
                if key and (st or x.get("source_url") or x.get("aid") or isinstance(x.get("locator"),dict)):
                    old=seen.get(key); rank={"Discovered":1,"Indexed":2,"Parsed":3,"Linked":4,"Verified":5,None:0}
                    if old is None or rank.get(st,0)>rank.get(old,0): seen[key]=st
            for field,v in x.items():
                if field in ("blocked_candidates","excluded_candidates"): continue
                if isinstance(v,(dict,list)): stack.append(v)
        elif isinstance(x,list): stack.extend(x)
canonical_identity_keys=set()
for fp in items:
    try: obj=json.loads(fp.read_text(encoding="utf-8"))
    except Exception: continue
    stack=[obj]
    while stack:
        x=stack.pop()
        if isinstance(x,dict):
            if is_source_record(x):
                canonical_identity_keys.update(identity_keys(x))
            for field,v in x.items():
                if field in ("blocked_candidates","excluded_candidates"): continue
                if isinstance(v,(dict,list)): stack.append(v)
        elif isinstance(x,list): stack.extend(x)

status_counts={k:0 for k in PIPE}
for st in seen.values():
    if st in status_counts: status_counts[st]+=1

# Reconcile staging against canonical by stable item identity. A stale promotion_queue=true
# must never inflate the actionable backlog after that item has already been promoted.
staging_records=0; promotion_ready=0; promotion_queue_physical=0; already_canonical_queued=0
promotion_ready_by_batch=[]
for fp in batches:
    try: obj=json.loads(fp.read_text(encoding="utf-8"))
    except Exception: continue
    recs=obj.get("records") if isinstance(obj,dict) else None
    if isinstance(recs,list):
        staging_records+=len(recs)
        actionable=[]
        for r in recs:
            if not isinstance(r,dict) or r.get("promotion_queue") is not True: continue
            promotion_queue_physical+=1
            keys=identity_keys(r)
            key=keys[0] if keys else None
            if any(k in canonical_identity_keys for k in keys):
                already_canonical_queued+=1
                continue
            promotion_ready+=1
            actionable.append({"staging_id":r.get("staging_id") or r.get("id"),"key":key,"source_url":r.get("source_url"),"verification_status":r.get("verification_status"),"context_status":r.get("context_status")})
        if actionable:
            promotion_ready_by_batch.append({"batch":str(fp.relative_to(ROOT)),"count":len(actionable),"records":actionable})
    elif isinstance(obj,dict):
        m=obj.get("manifest") or {}
        if isinstance(m,dict) and isinstance(m.get("record_count"),int): staging_records+=m["record_count"]
state_path=ROOT/"data/project-state.json"; state=json.loads(state_path.read_text(encoding="utf-8")); counts=state.get("current_counts") or {}
external=counts.get("external_inventory_mapped_minimum") or counts.get("external_discovery_records_reported_nonoverlap_minimum")
today=datetime.date.today().isoformat()
out={"generated":today,"external_inventory_mapped_minimum":external,"staging_batch_files":len(batches),"staging_manifest_files":len(manifests),"staging_records_physical_sum":staging_records,"promotion_queue_physical_records":promotion_queue_physical,"promotion_queue_already_canonical":already_canonical_queued,"promotion_ready_records":promotion_ready,"canonical_json_files":len(items),"canonical_unique_item_keys":len(seen),"evidence_family_files":evidence_files,"status_counts_unique_keys":status_counts,"verified_unique_item_keys":status_counts["Verified"],"counting_note":"Automated filesystem reconciliation. Unique item counts deduplicate by AID, then source URL, then ID. promotion_ready_records excludes stale staging queue flags whose stable item key already exists in canonical. Evidence-family files are counted separately."}
(ROOT/"data/public-metrics.json").write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
(ROOT/"data/promotion-ready-reconciled.json").write_text(json.dumps({"generated":today,"identity_policy":"match any stable AID, source URL, staging stable key, or ID","actionable_count":promotion_ready,"already_canonical_queued":already_canonical_queued,"batches":sorted(promotion_ready_by_batch,key=lambda x:(-x["count"],x["batch"]))},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
state["current_counts"]={"external_inventory_mapped_minimum":external,"staging_batch_files":out["staging_batch_files"],"staging_manifest_files":out["staging_manifest_files"],"staging_records_physical_sum":out["staging_records_physical_sum"],"promotion_queue_physical_records":promotion_queue_physical,"promotion_queue_already_canonical":already_canonical_queued,"promotion_ready_records":out["promotion_ready_records"],"canonical_json_files":out["canonical_json_files"],"canonical_unique_item_keys":out["canonical_unique_item_keys"],"evidence_family_files":out["evidence_family_files"],"verified_unique_item_keys":out["verified_unique_item_keys"],"status_counts_unique_keys":out["status_counts_unique_keys"]}
if isinstance(state.get("verification_surge"),dict): state["verification_surge"]["current_promotion_ready_backlog"]=promotion_ready
state["last_updated"]=today
state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print(json.dumps(out,ensure_ascii=False))

search_entries={}
all_search_entries=[]
def flatten_terms(v):
    if v is None:return []
    if isinstance(v,str):return [v]
    if isinstance(v,(int,float)):return [str(v)]
    if isinstance(v,list):
        z=[]
        for x in v:z.extend(flatten_terms(x))
        return z
    if isinstance(v,dict):
        z=[]
        for x in v.values():z.extend(flatten_terms(x))
        return z
    return []
def candidate_dicts(obj):
    out=[]; stack=[obj]
    while stack:
        x=stack.pop()
        if isinstance(x,dict):
            # Existing-identity update descriptors carry AID, item id and Evidence Family
            # for auditability, but they are not additional canonical source records.
            # Counting them here created false collisions (for example AID 2989153)
            # and could let an audit descriptor shadow the actual inspected item.
            audit_descriptor = (
                x.get("action") == "enriched_existing_identity_in_place"
                or x.get("existing_identity") is True
                or x.get("body_text_inspected") is True
                or x.get("inspected_original_language_body") is True
                or (x.get("result") in {"body_inspected", "blocked", "excluded", "not_promoted"} and "aid" in x)
                or ("reason" in x and "handling" in x and "aid" in x)
                or ("canonical_file" in x and "propositions_added" in x and "total_propositions_after" in x)
                or ("identity_key" in x and "canonical_records_found" in x)
            )
            if not audit_descriptor and is_source_record(x) and stable_key(x) and (x.get("title") or x.get("summary_researcher") or x.get("source_url") or isinstance(x.get("provenance"),dict)):out.append(x)
            for field,v in x.items():
                if field in ("blocked_candidates","excluded_candidates"): continue
                if isinstance(v,(dict,list)):stack.append(v)
        elif isinstance(x,list):stack.extend(x)
    return out
rank={"Discovered":1,"Indexed":2,"Parsed":3,"Linked":4,"Verified":5,None:0}
for fp in items:
    try:obj=json.loads(fp.read_text(encoding="utf-8"))
    except Exception:continue
    if "evidence-family" in fp.name or (isinstance(obj,dict) and str(obj.get("type","")).lower()=="evidencefamily"):continue
    for x in candidate_dicts(obj):
        key=stable_key(x)
        if not key:continue
        st=status_of(x); prov=x.get("provenance") if isinstance(x.get("provenance"),dict) else {}; access=x.get("access") if isinstance(x.get("access"),dict) else {}; tax=x.get("taxonomy") if isinstance(x.get("taxonomy"),dict) else {}; loc=x.get("locator") if isinstance(x.get("locator"),dict) else {}; prop=x.get("propositions") if isinstance(x.get("propositions"),dict) else {}
        summary=x.get("summary_researcher") or x.get("summary") or x.get("description") or ""
        raw_context=x.get("context_status") or "unknown"
        context_status={"complete":"complete","partial":"partial","unknown":"unknown","substantial":"partial"}.get(str(raw_context).lower(),"unknown")
        verification_scope=x.get("verification_scope") or prov.get("verification_scope") or prov.get("textual_status") or prov.get("editorial_scope")
        witness_provenance=x.get("witness_provenance") or x.get("source_witness") or prov.get("source_witness") or x.get("witness_type")
        explicit_props=x.get("response_propositions") or prop.get("response_propositions") or []
        explicit_content_flag=x.get("has_content_evidence") if "has_content_evidence" in x else prop.get("has_content_evidence")
        # summary_researcher/summary may be used only as an explicitly DERIVED
        # editorial proposition when the item has both scope and witness provenance.
        # It is never represented as a verbatim quotation or independent witness.
        if explicit_content_flag is False:
            response_props=[]
            proposition_origin=x.get("proposition_origin") or prop.get("proposition_origin")
            proposition_verbatim=x.get("proposition_verbatim") if "proposition_verbatim" in x else prop.get("proposition_verbatim")
        elif explicit_props:
            response_props=explicit_props
            proposition_origin=x.get("proposition_origin") or prop.get("proposition_origin") or "explicit_proposition_field"
            proposition_verbatim=x.get("proposition_verbatim") if "proposition_verbatim" in x else prop.get("proposition_verbatim")
        elif summary and verification_scope and witness_provenance:
            response_props=[summary]
            proposition_origin="editorial_summary_derived"
            proposition_verbatim=False
        else:
            response_props=[]
            proposition_origin=None
            proposition_verbatim=None
        source_url=manifestation_url(x,prov)
        aid_value=x.get("aid") or loc.get("aid")
        if not aid_value and source_url:
            match=re.search(r"/aid/(\d+)(?:/|$)",str(source_url))
            if match: aid_value=int(match.group(1))
        search_status=st or x.get("pipeline_status") or x.get("verification_status") or "unknown"
        integrity_issues=[]
        # Canonical pipeline status and search-answer eligibility are separate.
        # A bibliographically Verified item lacking explicit scope/provenance must
        # not receive a content-level Verified boost in the answer engine.
        if response_props and search_status=="Verified":
            if not verification_scope: integrity_issues.append("verified_content_missing_scope")
            if not witness_provenance: integrity_issues.append("verified_content_missing_witness_provenance")
            if integrity_issues: search_status="Linked"
        entry={"key":key,"id":x.get("id"),"title":x.get("title") or x.get("id") or key,"summary":summary,"source_class":x.get("source_class") or x.get("collection") or x.get("type"),"type":x.get("type") or prop.get("type"),"collection":x.get("collection") or prop.get("collection"),"original_language":x.get("original_language") or prop.get("original_language"),"translation_status":x.get("translation_status") or prop.get("translation_status"),"independent_witness":x.get("independent_witness") if "independent_witness" in x else prop.get("independent_witness"),"parent_evidence_family_id":x.get("parent_evidence_family_id") or prop.get("parent_evidence_family_id"),"translation_of_evidence_family_id":x.get("translation_of_evidence_family_id") or prop.get("translation_of_evidence_family_id"),"witness_type":x.get("witness_type") or prop.get("witness_type"),"witness_group_id":x.get("witness_group_id") or prop.get("witness_group_id"),"status":search_status,"canonical_status":st or x.get("pipeline_status") or x.get("verification_status") or "unknown","context_status":context_status,"context_status_raw":raw_context if str(raw_context).lower()!=context_status else None,"date":x.get("date_original") or x.get("event_date") or x.get("event_date_hebrew"),"date_precision":x.get("date_precision") or prop.get("date_precision"),"language":x.get("language") or "unknown","proposition_language":x.get("proposition_language") or prop.get("proposition_language"),"source_url":source_url,"aid":aid_value,"locator":loc or x.get("locator"),"rights_status":x.get("rights_status") or access.get("rights_status"),"publisher_terms":tax.get("publisher_index_terms") or [],"research_terms":tax.get("research_terms") or [],"relations":x.get("relations") if isinstance(x.get("relations"),list) else [],"canonical_file":str(fp.relative_to(ROOT)),"documented_circumstances":x.get("documented_circumstances") or prop.get("documented_circumstances"),"question_or_problem":x.get("question_or_problem") or prop.get("question_or_problem"),"response_propositions":response_props,"response_proposition_locators":x.get("response_proposition_locators") or prop.get("response_proposition_locators") or [],"conditions_or_qualifications":x.get("conditions_or_qualifications") or prop.get("conditions_or_qualifications") or [],"audience":x.get("audience") or prop.get("audience"),"verification_scope":verification_scope,"witness_provenance":witness_provenance,"provenance":prov or None,"evidence_family_id":x.get("evidence_family_id") or prop.get("evidence_family_id"),"primary_secondary_status":x.get("primary_secondary_status") or prop.get("primary_secondary_status"),"author_role":x.get("author_role") or prop.get("author_role"),"author_name":x.get("author_name") or prop.get("author_name"),"signatory":x.get("signatory") or prop.get("signatory"),"signatory_role":x.get("signatory_role") or prop.get("signatory_role"),"authorship_status":x.get("authorship_status") or prov.get("authorship_status"),"has_content_evidence":bool(response_props) and explicit_content_flag is not False,"proposition_origin":proposition_origin,"proposition_verbatim":proposition_verbatim,"evidence_integrity_issues":integrity_issues}
        # Authorship direction is a source boundary, not display-only metadata.
        # Preserve it so the answer engine can distinguish a letter to the Rebbe
        # from a reply authored by him.
        entry["source_role"]=x.get("source_role") or prop.get("source_role")
        # One publisher URL may contain separate document components, such as
        # a recipient's testimony and a letter excerpt in the same family.
        component_id=x.get("document_component_id") or x.get("source_component_id")
        if component_id:
            entry["document_component_id"]=str(component_id)
        if response_props and proposition_origin != "editorial_summary_derived":
            entry["proposition_verification"]=x.get("proposition_verification") or prop.get("proposition_verification")
            entry["proposition_source_locator"]=x.get("proposition_source_locator") or prop.get("proposition_source_locator")
            # Older inspected batches sometimes stored one shared locator for
            # several paraphrased claims.  The public answer index is claim-level:
            # expand the verified fallback so every proposition carries a usable
            # locator, while preserving any more-specific locators already stored.
            locators=list(entry.get("response_proposition_locators") or [])[:len(response_props)]
            fallback=entry.get("proposition_source_locator")
            for i in range(len(response_props)):
                if i>=len(locators): locators.append(fallback)
                elif not locators[i]: locators[i]=fallback
            entry["response_proposition_locators"]=locators
        # Persist the same content-readiness decision used by reconciliation and answer ranking.
        # Consumers must not infer eligibility from a title, synopsis, or pipeline status.
        entry["answer_eligible"]=bool(answer_eligible(entry))
        entry["search_text"]=" ".join(flatten_terms([entry["title"],entry["summary"],entry["source_class"],entry["author_role"],entry["author_name"],entry["signatory"],entry["signatory_role"],entry["authorship_status"],entry["date"],entry["language"],entry["original_language"],entry["proposition_language"],entry["publisher_terms"],entry["research_terms"],entry["question_or_problem"],entry["response_propositions"],entry["witness_group_id"],entry["conditions_or_qualifications"],entry["audience"],entry["aid"],entry["locator"]]))
        all_search_entries.append(entry)
        old=search_entries.get(key)
        # Prefer inspected answer evidence over a duplicate catalog-only record.
        # Multiple inspected batches may enrich the *same* source identity and
        # Evidence Family in place.  Preserve one witness, but union its
        # proposition/locator pairs so a later enrichment cannot disappear merely
        # because an earlier record had the same eligibility/status rank.
        priority=lambda e:(bool(answer_eligible(e)),rank.get(e.get("status"),0))
        if old is None:
            search_entries[key]=entry
        elif old.get("evidence_family_id") and old.get("evidence_family_id")==entry.get("evidence_family_id"):
            preferred=entry if priority(entry)>priority(old) else old
            other=old if preferred is entry else entry
            merged=dict(preferred)
            merged_props=[]
            merged_locs=[]
            seen_props=set()
            for witness in (preferred,other):
                props=witness.get("response_propositions") or []
                locs=witness.get("response_proposition_locators") or []
                fallback=witness.get("proposition_source_locator")
                for i,prop_text in enumerate(props):
                    normalized=re.sub(r"\s+"," ",str(prop_text).strip()).casefold()
                    if not normalized or normalized in seen_props:continue
                    seen_props.add(normalized)
                    merged_props.append(prop_text)
                    merged_locs.append(locs[i] if i<len(locs) else fallback)
            merged["response_propositions"]=merged_props
            merged["response_proposition_locators"]=merged_locs
            merged["has_content_evidence"]=bool(merged_props)
            merged["answer_eligible"]=bool(answer_eligible(merged))
            merged["search_text"]=" ".join(flatten_terms([merged["title"],merged["summary"],merged["source_class"],merged["author_role"],merged["author_name"],merged["signatory"],merged["signatory_role"],merged["authorship_status"],merged["date"],merged["language"],merged["original_language"],merged["proposition_language"],merged["publisher_terms"],merged["research_terms"],merged["question_or_problem"],merged["response_propositions"],merged["witness_group_id"],merged["conditions_or_qualifications"],merged["audience"],merged["aid"],merged["locator"]]))
            search_entries[key]=merged
        elif priority(entry)>priority(old):
            search_entries[key]=entry
search_index={"generated":today,"count":len(search_entries),"entries":sorted(search_entries.values(),key=lambda e:(0 if e.get("status")=="Verified" else 1,str(e.get("date") or ""),str(e.get("title") or "")))}
# This generated index is shipped to browsers; compact JSON cuts repository and
# deployment transfer size without changing any record or field.
(ROOT/"data/public-search-index.json").write_text(json.dumps(search_index,ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")

# Reconcile every pending contiguous manual-batch chain, not only the newest chain.
# Older pending chains can be separated from the latest chain by already-reconciled
# batches; they still need their own historical snapshots and full identity audits.
manual_batch_paths=sorted(fp for fp in items if re.fullmatch(r"content-research-batch-\d{3}-\d{4}-\d{2}-\d{2}\.json",fp.name))
manual_batches=[]
for fp in manual_batch_paths:
    try: data=json.loads(fp.read_text(encoding="utf-8"))
    except Exception: continue
    if isinstance(data,dict): manual_batches.append({"path":fp,"data":data})

# Repair stale/null historical boundaries from measured adjacent snapshots.  This
# is deliberately limited to consecutive, completed manual batches; gaps,
# excluded preflights and pending batches are never bridged with an assumption.
readiness_keys=("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")
for previous_info,current_info in zip(manual_batches,manual_batches[1:]):
    previous,current=previous_info["data"],current_info["data"]
    try: consecutive=int(str(current.get("batch_id")))==int(str(previous.get("batch_id")))+1
    except (TypeError,ValueError): consecutive=False
    previous_after=previous.get("metrics_actual_after")
    current_after=current.get("metrics_actual_after")
    completed=current.get("reconciliation_status") in ("reconciled","reconciled_with_variance")
    missing_before=not isinstance(current.get("metrics_actual_before"),dict)
    measurable=(isinstance(previous_after,dict) and isinstance(current_after,dict)
                and all(k in previous_after and k in current_after for k in readiness_keys))
    if not (consecutive and completed and missing_before and measurable
            and current.get("reconciliation_excluded") is not True):
        continue
    current["metrics_actual_before"]={k:int(previous_after[k]) for k in readiness_keys}
    current["metrics_actual_before_status"]="backfilled_from_previous_consecutive_measured_snapshot"
    current["metrics_delta_actual"]={k:int(current_after[k])-int(previous_after[k]) for k in readiness_keys}
    current_info["path"].write_text(json.dumps(current,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def is_pending_batch(data):
    # Historical batches explicitly marked as outside the active contiguous
    # reconciliation chain remain pending. A partial preflight must never be
    # rewritten as a completed full-index scan merely because later runs can
    # inspect the current corpus.
    if data.get("reconciliation_excluded") is True:
        return False
    # A previously completed pass can uncover a canonical identity collision that
    # is repaired later by linking both presentations to one Evidence Family.
    # Re-audit those batches instead of freezing stale collision metadata forever.
    dedup=data.get("deduplication_check") if isinstance(data.get("deduplication_check"),dict) else {}
    if dedup.get("canonical_identity_collisions"):
        return True
    integrity=data.get("reconciliation_identity_integrity") if isinstance(data.get("reconciliation_identity_integrity"),dict) else {}
    if data.get("reconciliation_status")=="reconciled_with_variance" and integrity.get("passed") is False:
        return True
    summary=(state.get("development_recovery") or {}).get("last_batch_summary") or {}
    if (str(summary.get("batch_id") or "")==str(data.get("batch_id") or "")
            and summary.get("reconciliation_status") in ("pending","pending_reconciliation")
            and data.get("reconciliation_status") in ("reconciled","reconciled_with_variance")):
        return True
    return (data.get("reconciliation_status") in ("pending","pending_reconciliation")
            or data.get("status") in ("pending","pending_reconciliation"))

selected_batches=[]
selected_chain_starts=set()
pending_chain=[]
for info in manual_batches:
    data=info["data"]
    if not is_pending_batch(data):
        if pending_chain:
            selected_chain_starts.add(len(selected_batches))
            selected_batches.extend(pending_chain)
            pending_chain=[]
        continue
    if pending_chain:
        previous=pending_chain[-1]["data"]
        if (previous.get("metrics_expected_after") or {}) != (data.get("metrics_before") or {}):
            selected_chain_starts.add(len(selected_batches))
            selected_batches.extend(pending_chain)
            pending_chain=[]
    if not pending_chain:
        selected_chain_starts.add(len(selected_batches))
    pending_chain.append(info)
if pending_chain:
    selected_chain_starts.add(len(selected_batches))
    selected_batches.extend(pending_chain)

manual_batch_positions={str(info["path"]):i for i,info in enumerate(manual_batches)}
reconciliation_audit_history=list((state.get('development_recovery') or {}).get('reconciliation_chain') or [])
previous_snapshot_metrics=None
for selected_index, batch_info in enumerate(selected_batches):
    if selected_index in selected_chain_starts:
        previous_snapshot_metrics=None
        # A collision repair can re-open a batch that already has a historical
        # predecessor. Preserve that measured boundary instead of turning the
        # re-audit into a synthetic chain with an unknown before-count.
        reauditing=batch_info["data"].get("reconciliation_status") in ("reconciled","reconciled_with_variance")
        if reauditing:
            position=manual_batch_positions.get(str(batch_info["path"]),0)
            if position>0:
                prior=manual_batches[position-1]["data"].get("metrics_actual_after")
                if isinstance(prior,dict): previous_snapshot_metrics=prior
    batch_path=batch_info["path"]; batch_data=batch_info["data"]
    batch_label=re.search(r"content-research-batch-(\d+)-",batch_path.name).group(1)
    target_identities=[]
    def add_target(identity_key, aid=None, item_id=None, requires_answer_eligible=False):
        existing=next((t for t in target_identities if t["key"]==identity_key),None)
        if existing:
            existing["requires_answer_eligible"]=bool(existing.get("requires_answer_eligible") or requires_answer_eligible)
        elif identity_key:
            target_identities.append({"key":identity_key,"aid":aid,"id":item_id,"requires_answer_eligible":bool(requires_answer_eligible)})
    for record in batch_data.get("records",[]):
        if not isinstance(record,dict): continue
        keys=identity_keys(record); stable=keys[0] if keys else None
        if stable:
            aid=str(record.get("aid") or "")
            add_target(stable,aid if aid else None,record.get("id"),bool(record.get("has_content_evidence") and record.get("response_propositions")))
    for update in batch_data.get("existing_identity_updates",[]):
        aid=str(update.get("aid") or "")
        if aid.isdigit():
            add_target("aid:"+aid,aid,update.get("id"),True)
        else:
            identity=str(update.get("identity") or update.get("id") or "")
            match=re.search(r"(\d+)$",identity)
            if match: add_target("aid:"+match.group(1),match.group(1),update.get("id"),True)
            else:
                item_id=str(update.get("id") or identity)
                add_target("id:"+item_id,None,item_id,True)
    for alias in batch_data.get("identity_alias_audit_targets",[]):
        alias_aid=str(alias.get("alias_aid") or ""); canonical_aid=str(alias.get("canonical_aid") or "")
        if alias_aid.isdigit(): add_target("aid:"+alias_aid,alias_aid,None)
        if canonical_aid.isdigit(): add_target("aid:"+canonical_aid,canonical_aid,None)
    for recheck in batch_data.get("existing_identity_rechecks",[]):
        recheck_aid,recheck_id=identity_reference(recheck)
        # A recheck may deliberately confirm a metadata-only or blocked item and
        # add no proposition; presence is required, answer eligibility is not.
        if recheck_aid.isdigit(): add_target("aid:"+recheck_aid,recheck_aid,recheck_id,False)

    # Exclude later manual batches to calculate the actual corpus snapshot immediately
    # after this batch. Use all entries, not only the final deduplicated index.
    manual_index=manual_batch_positions[str(batch_path)]
    later_infos=manual_batches[manual_index+1:]
    later_paths={str(x["path"].relative_to(ROOT)) for x in later_infos}
    # Exclude every later manual batch, including batches already reconciled in
    # another chain. Later in-place updates must not leak into this snapshot.
    later_in_place_exclusions={}
    later_batches_with_in_place_updates=[]
    for later_info in later_infos:
        later_data=later_info["data"]
        later_batch_id=str(later_data.get("batch_id") or "")
        for update in later_data.get("existing_identity_updates",[]):
            canonical_file=str(update.get("canonical_file") or "")
            aid=str(update.get("aid") or "")
            if not canonical_file or canonical_file in later_paths or not aid: continue
            before=update.get("existing_propositions_before")
            after=update.get("total_propositions_after")
            excluded=set()
            if isinstance(before,int) and isinstance(after,int) and after>before:
                excluded.update(range(before,after))
            else:
                locators=update.get("locators") or ([update.get("locator")] if update.get("locator") else [])
                for entry in all_search_entries:
                    if entry.get("canonical_file")!=canonical_file or str(entry.get("aid") or "")!=aid: continue
                    entry_locators=entry.get("response_proposition_locators") or []
                    for locator in locators:
                        for prop_index,entry_locator in enumerate(entry_locators):
                            if prop_index not in excluded and str(entry_locator)==str(locator):
                                excluded.add(prop_index);break
            if excluded:
                later_in_place_exclusions.setdefault((canonical_file,aid),set()).update(excluded)
                later_batches_with_in_place_updates.append(later_batch_id)
    snapshot_by_key={}
    for entry in all_search_entries:
        if entry.get("canonical_file") in later_paths: continue
        adjusted=entry
        excluded=later_in_place_exclusions.get((str(entry.get("canonical_file") or ""),str(entry.get("aid") or "")),set())
        if excluded:
            adjusted=dict(entry)
            props=entry.get("response_propositions") or []
            locators=entry.get("response_proposition_locators") or []
            keep=[i for i in range(len(props)) if i not in excluded]
            adjusted["response_propositions"]=[props[i] for i in keep]
            adjusted["response_proposition_locators"]=[locators[i] for i in keep if i<len(locators)]
            if not adjusted["response_propositions"]: adjusted["has_content_evidence"]=False
        key=adjusted.get("key")
        if not key: continue
        old=snapshot_by_key.get(key)
        priority=lambda e:(bool(answer_eligible(e)),rank.get(e.get("status"),0))
        if old is None or priority(adjusted)>priority(old): snapshot_by_key[key]=adjusted
    snapshot_metrics=summarize(list(snapshot_by_key.values()))
    readiness_keys=("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")
    if previous_snapshot_metrics is None:
        # The first pending batch has no measured pre-chain snapshot. Its planning
        # boundary may be a forecast, so never relabel it as an actual baseline.
        batch_data["metrics_actual_before"]=None
        batch_data["metrics_actual_before_status"]="not_measured_at_start_of_pending_chain"
        batch_data["metrics_delta_actual"]=None
    else:
        batch_data["metrics_actual_before"]={k:int(previous_snapshot_metrics[k]) for k in readiness_keys}
        batch_data["metrics_actual_before_status"]="previous_batch_measured_snapshot"
        batch_data["metrics_delta_actual"]={k:snapshot_metrics[k]-batch_data["metrics_actual_before"][k] for k in readiness_keys}
    batch_data["metrics_actual_after"]=snapshot_metrics
    previous_snapshot_metrics=snapshot_metrics
    batch_data["reconciliation_snapshot_adjustment"]={
        "excluded_later_in_place_proposition_count":sum(len(v) for v in later_in_place_exclusions.values()),
        "affected_canonical_identity_count":len(later_in_place_exclusions),
        "later_batches_with_in_place_updates":sorted(set(later_batches_with_in_place_updates)),
        "policy":"Historical batch snapshots exclude all later manual batch files and proposition indices documented by later existing_identity_updates, including later batches that were already reconciled in a separate chain."
    }

    audit=[]; by_identity={target["key"]:[] for target in target_identities}
    for fp in items:
        try: obj=json.loads(fp.read_text(encoding="utf-8"))
        except Exception: continue
        if "evidence-family" in fp.name or (isinstance(obj,dict) and str(obj.get("type","")).lower()=="evidencefamily"): continue
        for x in candidate_dicts(obj):
            if not isinstance(x,dict) or not (x.get("id") or x.get("evidence_family_id")): continue
            for record_key in [key for key in identity_keys(x) if key in by_identity]:
                by_identity[record_key].append({"file":str(fp.relative_to(ROOT)),"id":x.get("id"),"evidence_family_id":x.get("evidence_family_id"),"independent_witness":x.get("independent_witness"),"status":status_of(x),"has_content_evidence":bool(x.get("has_content_evidence")),"proposition_count":len(x.get("response_propositions") or []),"proposition_origin":x.get("proposition_origin"),"proposition_verification":x.get("proposition_verification"),"proposition_source_locator":x.get("proposition_source_locator"),"verification_scope":x.get("verification_scope") or ((x.get("provenance") or {}).get("verification_scope") if isinstance(x.get("provenance"),dict) else None),"context_status":x.get("context_status")})
    for target in target_identities:
        selected=snapshot_by_key.get(target["key"]); matches=by_identity[target["key"]]
        family_ids=sorted({r.get("evidence_family_id") for r in matches if r.get("evidence_family_id")})
        same_family_duplicate=len(matches)>1 and len(family_ids)==1
        identity_collision=len(matches)>1 and not same_family_duplicate
        audit.append({"identity_key":target["key"],"aid":int(target["aid"]) if target.get("aid") and str(target["aid"]).isdigit() else None,"id":target.get("id"),"requires_answer_eligible":bool(target.get("requires_answer_eligible")),"canonical_records_found":len(matches),"matching_evidence_family_ids":family_ids,"same_family_duplicate":same_family_duplicate,"canonical_identity_collision":identity_collision,"records":matches,"selected_index_entry":{"present":bool(selected),"answer_eligible":bool(selected and answer_eligible(selected)),"status":selected.get("status") if selected else None,"evidence_family_id":selected.get("evidence_family_id") if selected else None,"canonical_file":selected.get("canonical_file") if selected else None,"proposition_count":len(selected.get("response_propositions") or []) if selected else 0,"proposition_source_locator":selected.get("proposition_source_locator") if selected else None,"independent_witness":selected.get("independent_witness") if selected else None} if selected else {"present":False}})
    expected=batch_data.get("metrics_expected_after")
    if isinstance(expected,dict) and expected:
        variance={k:snapshot_metrics[k]-int(expected.get(k,snapshot_metrics[k])) for k in ("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")}
        batch_data["reconciliation_variance"]=variance
        batch_data["reconciliation_comparison_status"]="compared_to_projection"
        batch_data["reconciliation_status"]="reconciled" if all(v==0 for v in variance.values()) else "reconciled_with_variance"
    else:
        # A batch without a forecast is still fully reconcilable: report measured before/after
        # counts, but do not manufacture a zero variance against an empty expectation.
        batch_data["reconciliation_variance"]=None
        batch_data["reconciliation_comparison_status"]="not_applicable_no_projection"
        batch_data["reconciliation_note"]="Canonical metrics were measured directly; no post-batch projection was stored, so projection variance is not applicable."
        batch_data["reconciliation_status"]="reconciled"
    batch_data["status"]=batch_data["reconciliation_status"]
    batch_data["reconciled_at"]=datetime.datetime.now(datetime.timezone.utc).isoformat()
    dedup=batch_data.get("deduplication_check")
    if isinstance(dedup,dict):
        collisions=[x.get("aid") for x in audit if x.get("canonical_identity_collision")]
        collision_details=[{"aid":x.get("aid"),"records":[{"file":r.get("file"),"id":r.get("id"),"status":r.get("status"),"evidence_family_id":r.get("evidence_family_id")} for r in x.get("records",[])]} for x in audit if x.get("canonical_identity_collision")]
        dedup["canonical_identity_collision_details"]=collision_details
        print("canonical_identity_collision_details",json.dumps(collision_details,ensure_ascii=False))
        same_family=[{"aid":x.get("aid"),"evidence_family_id":(x.get("matching_evidence_family_ids") or [None])[0],"files":sorted({r.get("file") for r in x.get("records",[]) if r.get("file")})} for x in audit if x.get("same_family_duplicate")]
        missing=[x.get("aid") for x in audit if not x.get("selected_index_entry",{}).get("present")]
        dedup["same_family_duplicate_presentations"]=same_family
        dedup["full_index_scan_available"]=True
        dedup["full_index_scan_pending_reconciliation"]=False
        dedup["post_addition_canonical_scan_pending"]=False
        dedup["full_index_scan_completed_at"]=today
        dedup["reconciled_identity_count"]=len(audit)
        dedup["canonical_identity_collisions"]=collisions
        dedup["missing_canonical_identities"]=missing
        dedup["all_target_identities_answer_eligible"]=bool(audit) and all((not x.get("requires_answer_eligible")) or x.get("selected_index_entry",{}).get("answer_eligible") for x in audit)
        identity_integrity_ok=(not collisions and not missing and dedup["all_target_identities_answer_eligible"])
        batch_data["reconciliation_identity_integrity"]={"canonical_identity_collisions":collisions,"missing_canonical_identities":missing,"all_target_identities_answer_eligible":dedup["all_target_identities_answer_eligible"],"passed":identity_integrity_ok}
        if not identity_integrity_ok:
            batch_data["reconciliation_status"]="reconciled_with_variance"
            batch_data["status"]="reconciled_with_variance"
    state.setdefault("development_recovery",{})["last_reconciliation"]={
        "batch_id":batch_data.get("batch_id") or batch_label,"batch_file":str(batch_path.relative_to(ROOT)),"generated":today,
        "batch_record_count":len(target_identities),"new_source_identity_count":batch_data.get("new_source_identities"),
        "existing_identities_enriched":batch_data.get("existing_identities_enriched"),"source_bodies_inspected":batch_data.get("source_bodies_inspected"),
        "answer_eligible_selected_count":sum(1 for x in audit if x["selected_index_entry"].get("answer_eligible")),
        "selected_unique_evidence_families":len({x["selected_index_entry"].get("evidence_family_id") for x in audit if x["selected_index_entry"].get("answer_eligible") and x["selected_index_entry"].get("evidence_family_id")}),
        "non_independent_selected_count":sum(1 for x in audit if x["selected_index_entry"].get("answer_eligible") and x["selected_index_entry"].get("independent_witness") is False),
        "same_family_duplicate_count":sum(1 for x in audit if x.get("same_family_duplicate")),
        "canonical_identity_collision_count":sum(1 for x in audit if x.get("canonical_identity_collision")),
        "metrics_actual_before":batch_data["metrics_actual_before"],"metrics_actual_after":snapshot_metrics,"metrics_delta_actual":batch_data["metrics_delta_actual"],"reconciliation_variance":batch_data.get("reconciliation_variance"),"reconciliation_status":batch_data["reconciliation_status"],"items":audit}
    audit_history_entry={"batch_id":batch_data.get("batch_id") or batch_label,"batch_file":str(batch_path.relative_to(ROOT)),"metrics_actual_before":batch_data["metrics_actual_before"],"metrics_actual_after":snapshot_metrics,"metrics_delta_actual":batch_data["metrics_delta_actual"],"reconciliation_variance":batch_data.get("reconciliation_variance"),"reconciliation_status":batch_data["reconciliation_status"],"identity_count":len(audit),"batch_record_count":len(target_identities),"new_source_identity_count":batch_data.get("new_source_identities"),"existing_identities_enriched":batch_data.get("existing_identities_enriched"),"source_bodies_inspected":batch_data.get("source_bodies_inspected"),"answer_eligible_selected_count":sum(1 for x in audit if x["selected_index_entry"].get("answer_eligible")),"selected_unique_evidence_families":len({x["selected_index_entry"].get("evidence_family_id") for x in audit if x["selected_index_entry"].get("answer_eligible") and x["selected_index_entry"].get("evidence_family_id")} ),"non_independent_selected_count":sum(1 for x in audit if x["selected_index_entry"].get("answer_eligible") and x["selected_index_entry"].get("independent_witness") is False),"same_family_duplicate_count":sum(1 for x in audit if x.get("same_family_duplicate")),"canonical_identity_collision_count":sum(1 for x in audit if x.get("canonical_identity_collision")),"items":audit}
    existing_history_index=next((i for i,x in enumerate(reconciliation_audit_history) if str(x.get("batch_id"))==str(audit_history_entry["batch_id"])),None)
    if existing_history_index is None: reconciliation_audit_history.append(audit_history_entry)
    else: reconciliation_audit_history[existing_history_index]=audit_history_entry
    summary=state.setdefault("development_recovery",{}).get("last_batch_summary")
    if isinstance(summary,dict) and str(summary.get("batch_id"))==str(batch_data.get("batch_id")):
        readiness_keys=("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")
        summary["metrics_actual_before"]=batch_data["metrics_actual_before"]
        summary["metrics_actual_after"]={k:snapshot_metrics[k] for k in readiness_keys}
        summary["metrics_after_actual"]={k:snapshot_metrics[k] for k in readiness_keys}
        summary["metrics_delta_actual"]=batch_data["metrics_delta_actual"]
        summary["status"]=batch_data["reconciliation_status"]
        summary["reconciliation_status"]=batch_data["reconciliation_status"]
    batch_path.write_text(json.dumps(batch_data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

if selected_batches:
    readiness_state=state.setdefault("metrics_integrity",{}).setdefault("answer_readiness",{})
    first_data=selected_batches[0]["data"]; last_data=selected_batches[-1]["data"]
    if isinstance(first_data.get("metrics_before"),dict):
        readiness_state["before"]={k:first_data["metrics_before"][k] for k in ("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions") if k in first_data["metrics_before"]}
    if isinstance(first_data.get("metrics_actual_before"),dict):
        readiness_state["actual_before"]=first_data["metrics_actual_before"]
    if isinstance(last_data.get("metrics_expected_after"),dict):
        readiness_state["expected_after"]={k:last_data["metrics_expected_after"][k] for k in ("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions") if k in last_data["metrics_expected_after"]}
    state.setdefault("development_recovery",{})["reconciliation_chain"]=reconciliation_audit_history
    remaining_pending_ids=[str(info["data"].get("batch_id")) for info in manual_batches if is_pending_batch(info["data"])]
    readiness_state["pending_batches"]=remaining_pending_ids
    state.setdefault("development_recovery",{})["pending_reconciliation_batches"]=remaining_pending_ids
    state["development_recovery"]["last_reconciliation_pending"]=bool(remaining_pending_ids)
    # Keep the recovery cursor aligned with the repository's actual current batch.
    # The last completed batch is the newest batch whose full identity audit ran.
    dev_state=state.setdefault("development_recovery",{})
    if state.get("current_batch") is not None:
        dev_state["current_batch"]=str(state["current_batch"])
    if state.get("current_batch_file"):
        dev_state["current_batch_file"]=state["current_batch_file"]
    if selected_batches:
        current_id=str(state.get("current_batch") or "")
        current_history=next((x for x in reconciliation_audit_history if str(x.get("batch_id") or "")==current_id),None)
        if current_history and current_history.get("reconciliation_status") in ("reconciled","reconciled_with_variance"):
            dev_state["last_completed_batch"]=current_id
            dev_state["last_completed_batch_file"]=current_history.get("batch_file")
            # Historical re-audits must not move the recovery cursor backwards.
            dev_state["last_reconciliation"]={**current_history,"generated":today}
        else:
            latest_selected=max(selected_batches,key=lambda x:int(str(x["data"].get("batch_id") or "0")) if str(x["data"].get("batch_id") or "").isdigit() else -1)
            dev_state["last_completed_batch"]=str(latest_selected["data"].get("batch_id") or "")
            dev_state["last_completed_batch_file"]=str(latest_selected["path"].relative_to(ROOT))

# Keep the cursor correct even on a later no-op reconciliation run.
dev_state=state.setdefault("development_recovery",{})
current_id=str(state.get("current_batch") or "")
current_history=next((x for x in reconciliation_audit_history if str(x.get("batch_id") or "")==current_id),None)
if current_history and current_history.get("reconciliation_status") in ("reconciled","reconciled_with_variance"):
    dev_state["last_completed_batch"]=current_id
    dev_state["last_completed_batch_file"]=current_history.get("batch_file")
    dev_state["last_reconciliation"]={**current_history,"generated":today}

print("search_index_count",len(search_entries))
out.update(summarize(search_index["entries"]))
state["current_counts"].update({k:out[k] for k in
                               ("answer_eligible_unique_sources","content_verified_unique_sources",
                                "answer_eligible_propositions")})
if isinstance(state.get("metrics_integrity"),dict):
    integrity=state["metrics_integrity"]
    readiness=integrity.setdefault("answer_readiness",{})
    actual={k:out[k] for k in ("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")}
    readiness["actual_after"]=actual
    if selected_batches:
        latest_batch_data=selected_batches[-1]["data"]
        actual_before=latest_batch_data.get("metrics_actual_before")
        readiness["actual_before"]=actual_before
        readiness["actual_delta"]=latest_batch_data.get("metrics_delta_actual")
        if isinstance(actual_before,dict):
            readiness["before"]=actual_before
            integrity["before"]=actual_before
        batch_integrity_ok=all(x["data"].get("reconciliation_identity_integrity",{}).get("passed",False) for x in selected_batches)
        expected=readiness.get("expected_after")
        if isinstance(expected,dict) and expected:
            variance={k:actual[k]-int(expected.get(k,actual[k])) for k in actual}
            readiness["reconciliation_variance"]=variance
            readiness["reconciliation_comparison_status"]="compared_to_projection"
            readiness["reconciliation_status"]="reconciled" if all(v==0 for v in variance.values()) and batch_integrity_ok else "reconciled_with_variance"
        else:
            readiness["reconciliation_variance"]=None
            readiness["reconciliation_comparison_status"]="not_applicable_no_projection"
            readiness["reconciliation_status"]="reconciled" if batch_integrity_ok else "reconciled_with_variance"
        integrity["actual_after"]=actual
        integrity["expected_after"]=readiness.get("expected_after")
        integrity["reconciliation_variance"]=readiness.get("reconciliation_variance")
        integrity["reconciliation_status"]=readiness["reconciliation_status"]
        integrity["status"]="reconciled_pending_commit" if readiness["reconciliation_status"]=="reconciled" else "reconciled_with_variance_pending_commit"
        integrity["last_reconciled_at"]=today

actual_metrics={k:out[k] for k in ("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")}
# A no-op batch run can still change the measured corpus when reconciliation
# logic is corrected (for example, recovering distinct inspected propositions
# that were previously shadowed by an earlier record of the same identity).
# Keep the live/current summary aligned with the freshly derived metrics rather
# than leaving a stale snapshot merely because no new batch was pending.
current_id=str(state.get("current_batch") or "")
current_summary=state.setdefault("development_recovery",{}).get("last_batch_summary")
if isinstance(current_summary,dict) and str(current_summary.get("batch_id") or "")==current_id and current_summary.get("reconciliation_status") in ("reconciled","reconciled_with_variance"):
    before=current_summary.get("metrics_actual_before") or current_summary.get("metrics_actual_after") or actual_metrics
    current_summary["metrics_actual_after"]=actual_metrics
    current_summary["metrics_after_actual"]=actual_metrics
    current_summary["metrics_delta_actual"]={k:actual_metrics[k]-int(before.get(k,actual_metrics[k])) for k in actual_metrics}
    current_summary["content_readiness_note"]="Current metrics were re-derived from the corpus; same-identity/same-family presentations are one source while their distinct inspected propositions are merged."
current_history=next((x for x in reconciliation_audit_history if str(x.get("batch_id") or "")==current_id),None)
if isinstance(current_history,dict):
    before=current_history.get("metrics_actual_before") or current_history.get("metrics_actual_after") or actual_metrics
    current_history["metrics_actual_after"]=actual_metrics
    current_history["metrics_delta_actual"]={k:actual_metrics[k]-int(before.get(k,actual_metrics[k])) for k in actual_metrics}
    state["development_recovery"]["reconciliation_chain"]=reconciliation_audit_history
    state["development_recovery"]["last_reconciliation"]={**current_history,"generated":today}
if selected_batches:
    acquisition_path=ROOT/"data/acquisition/latest.json"
    if acquisition_path.exists():
        acquisition=json.loads(acquisition_path.read_text(encoding="utf-8"))
        def update_review(review, batch_info):
            if not isinstance(review,dict) or str(review.get("batch_id"))!=str(batch_info["data"].get("batch_id")): return
            batch_data=batch_info["data"]
            review["metrics_actual_before"]=batch_data.get("metrics_actual_before")
            review["metrics_actual_after"]=batch_data.get("metrics_actual_after")
            review["metrics_delta_actual"]=batch_data.get("metrics_delta_actual")
            review["reconciliation_variance"]=batch_data.get("reconciliation_variance")
            review["reconciliation_status"]=batch_data.get("reconciliation_status")
            review["status"]=batch_data.get("status")
            review["reconciled_at"]=batch_data.get("reconciled_at")
        for batch_info in selected_batches:
            update_review(acquisition.get("manual_web_review"),batch_info)
            update_review(acquisition.get("previous_manual_web_review"),batch_info)
            update_review(acquisition.get("last_manual_web_review"),batch_info)
            for review in acquisition.get("manual_web_review_history",[]):
                update_review(review,batch_info)
        acquisition["manual_web_review_current_metrics"]=actual_metrics
        acquisition_path.write_text(json.dumps(acquisition,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
# Also repair the current acquisition snapshot on reconciliation-only runs.
acquisition_path=ROOT/"data/acquisition/latest.json"
if acquisition_path.exists():
    acquisition=json.loads(acquisition_path.read_text(encoding="utf-8"))
    history=acquisition.setdefault("manual_web_review_history",[])
    history_by_id={str(x.get("batch_id")):x for x in history if isinstance(x,dict) and x.get("batch_id") is not None}
    history_fields=("batch_id","batch_date","status","reconciliation_status","new_source_identities","existing_identities_enriched","new_response_propositions","existing_response_propositions_added","total_new_paraphrase_entries","source_bodies_inspected","content_verified_unique_sources_added","metrics_actual_before","metrics_actual_after","metrics_delta_actual","reconciliation_variance","reconciled_at")
    for batch_info in manual_batches:
        batch_data=batch_info["data"]
        batch_id=str(batch_data.get("batch_id") or "")
        if not batch_id or batch_data.get("reconciliation_status") not in ("reconciled","reconciled_with_variance"):continue
        if batch_id not in history_by_id:
            review={k:batch_data.get(k) for k in history_fields}
            review["batch_id"]=batch_id
            review["batch_file"]=str(batch_info["path"].relative_to(ROOT))
            history.append(review)
            history_by_id[batch_id]=review
    history.sort(key=lambda x:int(str(x.get("batch_id") or "-1")) if str(x.get("batch_id") or "").isdigit() else -1)
    for field in ("manual_web_review","last_manual_web_review"):
        review=acquisition.get(field)
        if isinstance(review,dict) and str(review.get("batch_id") or "")==current_id and review.get("reconciliation_status") in ("reconciled","reconciled_with_variance"):
            before=review.get("metrics_actual_before") or review.get("metrics_actual_after") or actual_metrics
            review["metrics_actual_after"]={**actual_metrics,"content_readiness_note":"Re-derived from the corpus with same-identity proposition merging."}
            review["metrics_delta_actual"]={k:actual_metrics[k]-int(before.get(k,actual_metrics[k])) for k in actual_metrics}
    acquisition["manual_web_review_current_metrics"]=actual_metrics
    acquisition_path.write_text(json.dumps(acquisition,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
# Carry the most specific recorded access/content blocker into the regenerated
# queue.  Rebuilding the queue from canonical catalog entries must not erase the
# result of a later manual inspection (for example: a playable audio page with
# no readable transcript).
blocked_review_scope={}
for batch_info in manual_batches:
    batch_data=batch_info["data"]
    for field in ("blocked_candidates","excluded_candidates"):
        for candidate in batch_data.get(field) or []:
            if not isinstance(candidate,dict) or not candidate.get("reason"):continue
            scope="content_not_inspected: "+str(candidate["reason"])
            aid=str(candidate.get("aid") or "").strip()
            url=str(candidate.get("url") or candidate.get("source_url") or "").strip()
            if aid: blocked_review_scope["aid:"+aid]=scope
            if url: blocked_review_scope["url:"+url]=scope

def queue_record(entry):
    record={k:entry.get(k) for k in
            ("key","id","title","source_url","aid","language","canonical_file",
             "evidence_family_id","verification_scope")}
    aid=str(entry.get("aid") or "").strip()
    url=str(entry.get("source_url") or "").strip()
    recorded=blocked_review_scope.get("aid:"+aid) if aid else None
    recorded=recorded or (blocked_review_scope.get("url:"+url) if url else None)
    if recorded:record["verification_scope"]=recorded
    return record

ready_keys={e["key"] for e in search_index["entries"] if answer_eligible(e)}
review_candidates=[e for e in search_index["entries"]
                   if e.get("id") and e.get("source_url") and e["key"] not in ready_keys]
queue={"schema":"content-review-queue-v1","generated":today,
       "pending_online_items":len(review_candidates),
       "policy":"Navigation only. Open and inspect the authorized item text before adding "
                "propositions; never infer content from a title or scan index. "
                "A blocked source must be recorded and another candidate tried.",
       "records":[queue_record(e)
                  for e in sorted(review_candidates,key=lambda e:(
                      0 if str(e.get("language","")).lower() in {"hebrew","he"} else 1,
                      str(e.get("canonical_file")),str(e["key"])))]}
(ROOT/"data/content-review-queue.json").write_text(json.dumps(queue,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
(ROOT/"data/public-metrics.json").write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
state_path.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print("answer_eligible_unique_sources",out["answer_eligible_unique_sources"])
print("answer_readiness_metrics",json.dumps({k:out.get(k) for k in ("answer_eligible_unique_sources","content_verified_unique_sources","answer_eligible_propositions")},ensure_ascii=False))
audit_state=state.get("development_recovery",{}).get("last_reconciliation",{})
print("batch_reconciliation_audit",json.dumps({
    "batch_id":audit_state.get("batch_id"),
    "answer_eligible_selected_count":audit_state.get("answer_eligible_selected_count"),
    "selected_unique_evidence_families":audit_state.get("selected_unique_evidence_families"),
    "items":[{"aid":x.get("aid"),"canonical_records_found":x.get("canonical_records_found"),
              "selected_index_entry":{k:x.get("selected_index_entry",{}).get(k) for k in ("present","answer_eligible","evidence_family_id","canonical_file","canonical_status")}}
             for x in audit_state.get("items",[])]
},ensure_ascii=False))
