"""Claim checks and the release decision: which generated claims may be shown.

`CHECKS` is the one registry of what each check may do on its own (block or only signal the Judge).
`check_claims` runs the code checks on a draft, `release_claims` combines them with the Judge's verdict
and the claims' dependencies, and `failure_feedback` turns withheld claims into a repair request.
The model calls that produce the draft and the verdict live in claim_verification.
"""
import re
from typing import NamedTuple

import config
from app.services.citation_guard import verify_citations
from app.services.evidence import EvidenceContext, digest, is_official
from app.services.law.reference_parser import extract_law_reference, extract_law_references, reference_spans
from app.services.law.structure_parser import resolve_reference_target
from app.services.legal_figures import unsupported_figures
from app.services.temporal_scope import covered_by_current_version, unresolved_dates, versions_governing_together


def check_claims(draft, context, query):
    records = {r.id: r for r in context.records}
    issues = {i.id: i for i in context.plan.issues}
    ids = [c.id for c in draft.claims]
    checks = {}
    for n, claim in enumerate(draft.claims):
        errors = []
        linked = linked_context(claim, records)
        # Dates the claim's own cited versions are not shown to have governed.
        unresolved = unresolved_dates(context.plan.dates, linked.records)
        if ids.count(claim.id) != 1:
            errors.append("duplicate_claim_id")
        if claim.issue_id not in issues:
            errors.append("unknown_issue")
        issue = issues.get(claim.issue_id)
        if issue and claim.kind in {"legal", "source_summary"}:
            tax_terms = {"법인세법": r"법인세|법인소득|손금|익금|소득처분", "부가가치세법": r"부가가치세|부가세|매입세액|매출세액",
                         "소득세법": r"종합소득세|근로소득세|양도소득세"}
            mentioned = {law for law, pattern in tax_terms.items() if re.search(pattern, claim.text)}
            if issue.law in tax_terms and mentioned and issue.law not in mentioned:
                errors.append("tax_scope_mismatch")
            subjects = {i.subject for i in context.plan.issues if re.fullmatch(r"[A-Z]", i.subject)}
            observed = {s for s in subjects if re.search(r"\b" + s + r"(?:회사|사|가|는|의|에게|로)", claim.text)}
            if issue.subject in subjects and observed and issue.subject not in observed:
                errors.append("subject_scope_mismatch")
        if any(d not in ids[:n] for d in claim.depends_on):
            errors.append("invalid_dependency")
        if claim.kind == "fact":
            if claim.text not in query:
                errors.append("fact_not_in_question")
        elif not claim.citations:
            errors.append("missing_evidence")
        if issue and issue.kind == "analysis" and claim.kind in {"legal", "source_summary", "guidance"}:
            state = context.coverage.get(claim.issue_id, {})
            if state and (state.get("status") in {"unverified", "failed"} or not state.get("evidence_ids", [])):
                errors.append("issue_evidence_unavailable")
        elif context.coverage.get(claim.issue_id, {}).get("status") == "failed":
            errors.append("issue_execution_failed")
        if claim.kind == "legal" and unresolved:
            # Current-law records cannot establish a historical version interval.
            # An event between the cited version's effective date and today is
            # governed by that version (temporal_scope); any other date is not.
            errors.append("historical_version_required")
        if claim.kind == "source_summary":
            scope_text = claim.text + ' ' + ' '.join(claim.conditions)
            if not re.search(r"확보한|제공된|인용한|원문|시행본|인용 법령", scope_text):
                errors.append("source_scope_unstated")
            if unresolved and not re.search(r"적용.{0,25}(?:확인|확정|단정)|(?:확인|확정|단정).{0,25}적용", scope_text):
                errors.append("historical_scope_unstated")
        for cite in claim.citations:
            record = records.get(cite.evidence_id)
            if not record or digest(record.text) != record.content_hash or cite.quote not in record.text:
                errors.append("invalid_quote_or_evidence")
                continue
            if claim.kind in {"legal", "source_summary", "guidance"} and not is_official(record):
                errors.append("official_source_required")
            if claim.kind == "document" and record.origin != "user_document":
                errors.append("document_source_required")
        if PLACEHOLDER.search(claim.text + " " + " ".join(claim.conditions)):
            errors.append("unresolved_reference_placeholder")
        if claim.kind in {"legal", "source_summary"}:
            # A generated tax amount cannot borrow an unrelated valid citation:
            # it must appear in the question or in the official text this claim
            # cites. Calculator amounts are rendered separately from the engine.
            quoted = "\n".join(r.text for r in linked.records if is_official(r))
            for money in re.findall(r"\d[\d,]*(?:\.\d+)?\s*(?:억|천만|백만|만|천)?\s*원", claim.text):
                if re.search(r"세액|세금|가산세|납부|환급", claim.text) and re.sub(r"\s", "", money) not in re.sub(r"\s", "", quoted + query):
                    errors.append("generated_tax_amount_without_calculator")
            # Rates, thresholds and periods the cited text (or the question) does not contain.
            if unsupported_figures(claim.text + " " + " ".join(claim.conditions), quoted, query):
                errors.append("figure_not_in_source")
        # Existing exact law/subunit check also catches citations outside linked IDs.
        if unverified_citations(claim, linked):
            errors.append("reference_mismatch")
        if claim.kind in {"legal", "source_summary", "guidance"}:
            errors += ["prose_reference_mismatch"] * len(unmatched_references(claim, linked, query))
        checks[claim.id] = errors
    return checks


# Generated text names a cited source as [[E1]]; the server writes its law name and
# article, so a correct reference cannot be mistyped. Unknown or uncited handles
# stay in the text and withhold the claim.
PLACEHOLDER = re.compile(r"\[\[(E\d+)\]\]")


def render_placeholders(text, cited):
    return PLACEHOLDER.sub(lambda m: f"{cited[m[1]].law_name} {cited[m[1]].reference}" if m[1] in cited else m[0],
                           text)


def linked_context(claim, records):
    return EvidenceContext("", [records[c.evidence_id] for c in claim.citations if c.evidence_id in records])


def event_date_fields(dates, record, records, aliases):
    """What the models see about a source's versions for the event dates."""
    together = versions_governing_together(dates, record, list(records))
    fields = {"governs_event_dates": covered_by_current_version(dates, [record])}
    if together:
        # An article amended during the event period governs only through all its versions.
        fields["governs_with"] = [aliases[r.id] for r in together if r.id in aliases]
    return fields


def version_undetermined(claim, context):
    """A source summary whose cited versions are not shown to govern the event dates."""
    if claim.kind != "source_summary" or not context.plan.dates:
        return False
    return bool(unresolved_dates(context.plan.dates, linked_context(claim, {r.id: r for r in context.records}).records))


def current_version_note(claims, context):
    """One shared notice when dated legal claims rest on versions in force at the event."""
    records = {r.id: r for r in context.records}
    if not context.plan.dates or not any(
            claim.kind == "legal" and covered_by_current_version(
                context.plan.dates, linked_context(claim, records).records) for claim in claims):
        return None
    return ("> **적용 시점:** 질문의 사건일(" + ", ".join(context.plan.dates) + ")에 시행 중이던 법령 시행본을 "
            "기준으로 판단했습니다. 부칙의 적용례·경과규정과 조문별 시행일은 별도로 확인해야 합니다.")


def unverified_citations(claim, linked):
    return [f"{c.label} {c.law_name} {c.article_no}".strip()
            for c in verify_citations(claim.text, linked) if not c.verified]


def _names(text, reference):
    """Whether the text itself names this article: the same number, and the same law when the claim names one.

    The parser takes the words before an article as its law ("질문에 적힌 구 공정거래법 제64조") and reads a law in
    「」, or one followed by a parenthesis, as none. So the law is the word right before the article number, and it
    only has to occur in the text. A claim's "다른법 제2조" is not the text's bare "제2조".
    """
    if not any(other.article_no == reference.article_no for _, other in reference_spans(text or "")):
        return False
    law = (reference.law_name or "").split()
    return not law or re.sub(r"[「」]", "", law[-1]) in re.sub(r"[\s「」]", "", text)


def unmatched_references(claim, linked, query=""):
    """Prose references that none of the claim's own official citations establish.

    An article the question names, or that a cited provision itself names, is not a citation the claim invents:
    a claim must be able to say "「군용항공기지법」 제5조의 기지보호구역은 그 문언에 없다" about the article it was asked
    about. What the claim says of that article is still for the Judge.
    """
    unmatched = []
    for span, reference in reference_spans(claim.text):
        matched = False
        for record in linked.records:
            if is_official(record) and record.reference.startswith("부칙") and "부칙" in claim.text:
                # An addendum is cited as a whole ("부칙 제28293호"); its own articles (제2조) are named in prose.
                named = re.sub(r"\s", "", reference.law_name or "")
                if ((not named or named.endswith(re.sub(r"\s", "", record.law_name)))
                        and re.search(re.escape(reference.article_no) + r"(?![의\d])", record.text)):
                    matched = True
                    break
                continue
            stored = extract_law_reference(record.reference)
            if not is_official(record) or not stored or reference.article_no != stored.article_no:
                continue
            if reference.law_name and not re.sub(r"\s", "", reference.law_name).endswith(re.sub(r"\s", "", record.law_name)):
                continue
            target = resolve_reference_target(record.text, reference)
            if target is None or target.exists:
                matched = True
                break
        if not matched and not reference.law_name:
            # An unnamed reference the cited provision itself makes
            # (e.g. "제127조에 따라") is a cross-reference inside the
            # evidence, not a separate unsupported citation.
            matched = any(
                is_official(record) and reference.article_no in {
                    ref.article_no for ref in extract_law_references(record.text)}
                for record in linked.records)
        if not matched:
            matched = _names(query, reference) or any(
                is_official(record) and _names(record.text, reference) for record in linked.records)
        if not matched:
            unmatched.append(span.strip())
    return unmatched


class Check(NamedTuple):
    gate: str          # "block" or "signal"
    category: str      # integrity / repairable / evidence: how a retry may treat it
    detachable: bool   # a premise failing only such checks does not erase dependents
    fix: str = ""


# One registry decides, per check, whether it may withhold a claim on its own.
# block:  the code establishes a fact (quote, hash, source type, an article or
#         amount absent from the cited text, a date outside the cited version) or a
#         structural/Judge failure.
# signal: the code guesses meaning from words (a tax term, a subject letter, scope
#         phrasing). The Judge is told to verify that point and withholds through
#         its verdict; CLAIM_SIGNAL_GATE=block restores direct withholding.
# integrity failures are not rewritten; repairable ones are fixed against the same
# evidence; evidence failures need other sources or a semantic pass.
CHECKS = {
    "invalid_quote_or_evidence": Check("block", "integrity", False),
    "official_source_required": Check("block", "integrity", False),
    "document_source_required": Check("block", "integrity", False),
    "generated_tax_amount_without_calculator": Check("block", "integrity", False),
    "fact_not_in_question": Check("block", "integrity", False),
    # A signal until its wrong-block rate is measured on the official-answer set (ROADMAP); then
    # CLAIM_FIGURE_GATE=block makes it withhold on its own like the tax amount check.
    "figure_not_in_source": Check(config.CLAIM_FIGURE_GATE, "repairable", False,
        "주장에 쓴 세율·금액 기준·기간이 인용한 원문에 없습니다. 원문에 적힌 수치를 그대로 쓰거나(예: 100분의 20은 20%), "
        "그 수치가 적힌 조문을 인용하세요. 원문에 없는 수치는 쓰지 마세요."),
    "prose_reference_mismatch": Check("block", "repairable", True,
        "본문에 쓴 조문이 이 주장의 인용 근거가 아니고 그 원문에도 나오지 않습니다. 조문은 [[E1]]처럼 인용한 근거 ID로 표기하거나, 그 조문 근거를 인용에 추가하세요."),
    "reference_mismatch": Check("block", "repairable", True,
        "대괄호로 표기한 법령·조문이 인용 근거와 일치하지 않습니다. 조문은 [[E1]]처럼 인용한 근거 ID로 표기하세요."),
    "unresolved_reference_placeholder": Check("block", "repairable", True,
        "[[E번호]]는 이 주장이 인용한 근거 ID만 쓸 수 있습니다. 해당 근거를 인용에 추가하거나 표기를 지우세요."),
    "missing_evidence": Check("block", "repairable", False,
        "법적 주장에는 근거 인용이 필요합니다. 제공된 원문의 span_id를 인용하세요."),
    "invalid_dependency": Check("block", "repairable", False,
        "depends_on에는 앞에 나온 이 쟁점의 주장 ID만 넣으세요."),
    "dependency_withheld": Check("block", "repairable", False,
        "전제 주장이 보류되어 함께 보류됐습니다. 전제를 먼저 고치거나, 전제를 conditions에 둔 독립 조건부 주장으로 쓰세요."),
    "duplicate_claim_id": Check("block", "repairable", False, "주장 ID가 중복됐습니다. 고유한 ID를 쓰세요."),
    "unknown_issue": Check("block", "repairable", False, "이 호출의 쟁점 ID만 쓰세요."),
    "tax_scope_mismatch": Check("signal", "repairable", False,
        "이 쟁점의 세목이 아닌 다른 세목의 효과가 섞였습니다. 이 쟁점 세목의 효과만 쓰세요."),
    "subject_scope_mismatch": Check("signal", "repairable", False,
        "이 쟁점의 주체가 아닌 다른 주체를 서술했습니다. 이 쟁점 주체에 대해서만 쓰세요."),
    "source_scope_unstated": Check("signal", "repairable", True,
        "source_summary는 확보한 원문 기준의 설명임을 문장이나 conditions에 밝히세요."),
    "historical_scope_unstated": Check("signal", "repairable", True,
        "질문의 사건 시점에 적용되는 법령 버전을 확인하지 못했다는 점을 밝히세요."),
    "issue_evidence_unavailable": Check("block", "evidence", False),
    "issue_execution_failed": Check("block", "evidence", False),
    "historical_version_required": Check("block", "evidence", False,
        "인용한 근거가 사건 당시 시행본이 아니어서 legal 주장을 확정할 수 없습니다. governs_event_dates가 true인 근거(사건 당시 시행본)가 있으면 그것을 인용하고, governs_with가 있으면 목록의 시행본을 모두 인용하고, 없으면 확보한 원문 기준의 source_summary로 쓰세요."),
    "semantic_check_not_passed": Check("block", "evidence", False,
        "인용한 원문이 이 결론이나 적용을 뒷받침하지 않는다고 판정됐습니다. 여러 명제를 한 주장에 묶었다면 근거가 직접 뒷받침하는 명제만 남기고 나머지는 지우거나 별도 주장으로 나누며, 원문이 직접 말하는 범위로 줄이거나 조건을 명시하세요."),
}
INTEGRITY_ERRORS = frozenset(code for code, check in CHECKS.items() if check.category == "integrity")
REPAIRABLE_ERRORS = frozenset(code for code, check in CHECKS.items() if check.category == "repairable")
EVIDENCE_ERRORS = frozenset(code for code, check in CHECKS.items() if check.category == "evidence")
DETACHABLE_PREMISE_ERRORS = frozenset(code for code, check in CHECKS.items() if check.detachable)
SIGNAL_CHECKS = frozenset(code for code, check in CHECKS.items() if check.gate == "signal")
FIX_HINTS = {code: check.fix for code, check in CHECKS.items() if check.fix}


def error_category(code):
    check = CHECKS.get(code)
    return check.category if check else "integrity"  # Unknown codes get the strictest treatment.


def blocking_codes(codes):
    """Codes that withhold a claim without the Judge; unknown codes always block."""
    if config.CLAIM_SIGNAL_GATE == "block":
        return list(codes)
    return [code for code in codes if code not in SIGNAL_CHECKS]


def describe_problems(claim, codes, context, *, rejected=(), verdict=None, query=""):
    """Problem entries in source terms; evidence aliases change between calls."""
    records = {r.id: r for r in context.records}
    linked = linked_context(claim, records)
    issue = next((i for i in context.plan.issues if i.id == claim.issue_id), None)
    details = {
        "prose_reference_mismatch": lambda: unmatched_references(claim, linked, query),
        "reference_mismatch": lambda: unverified_citations(claim, linked),
        "unresolved_reference_placeholder": lambda: PLACEHOLDER.findall(claim.text + " " + " ".join(claim.conditions)),
        "tax_scope_mismatch": lambda: [issue.law] if issue else [],
        "subject_scope_mismatch": lambda: [issue.subject] if issue and issue.subject else [],
        "dependency_withheld": lambda: [key for key in claim.depends_on if key in rejected],
        "semantic_check_not_passed": lambda: [verdict.reason] if verdict else [],
        "figure_not_in_source": lambda: unsupported_figures(
            claim.text + " " + " ".join(claim.conditions),
            "\n".join(r.text for r in linked.records if is_official(r))),
    }
    problems = []
    for code in dict.fromkeys(codes):
        problem = {"code": code, "category": error_category(code)}
        detail = details[code]() if code in details else []
        if detail:
            problem["detail"] = list(dict.fromkeys(detail))
        if code in FIX_HINTS:
            problem["fix"] = FIX_HINTS[code]
        problems.append(problem)
    return problems


def failure_feedback(draft, rejected, judge, context, query, checks=None):
    """Withheld claims with every problem found, including signals the Judge upheld."""
    records = {r.id: r for r in context.records}
    verdicts = {row.claim_id: row for row in judge.claims} if judge else {}
    claims = {c.id: c for c in draft.claims}
    failed = []
    for claim_id, codes in rejected.items():
        claim = claims.get(claim_id)
        if claim is None:
            continue
        signals = [code for code in (checks or {}).get(claim_id, []) if code in SIGNAL_CHECKS]
        failed.append({"claim_id": claim_id, "text": claim.text, "kind": claim.kind,
                       "cited": list(dict.fromkeys(f"{r.law_name} {r.reference}"
                                                   for r in linked_context(claim, records).records)),
                       "problems": describe_problems(claim, [*codes, *signals], context, rejected=rejected, query=query,
                                                     verdict=verdicts.get(claim_id))})
    return failed


def release_claims(draft, checks, judge, plan, *, mode, coverage=None):
    judgments = {c.claim_id: c for c in judge.claims} if judge else {}
    released = []
    rejected = {}
    blocked_issues = {key for key, state in (coverage or {}).items()
                      if state.get("status") in {"failed", "unverified"}}
    def detachable(key):
        # A premise withheld only for citation notation, whose content the Judge
        # supported, does not invalidate a dependent claim that passed every
        # check on its own evidence. Any other premise failure still cascades.
        verdict = judgments.get(key)
        return (key in rejected and set(rejected[key]) <= DETACHABLE_PREMISE_ERRORS
                and verdict is not None and verdict.support == verdict.applicability == "supported")

    for claim in draft.claims:
        # Signals are verified by the Judge (server_flags); they do not withhold alone.
        reasons = blocking_codes(checks[claim.id])
        verdict = judgments.get(claim.id)
        needs_semantic_gate = mode == "enforce" or claim.kind in {"legal", "source_summary", "guidance"}
        if needs_semantic_gate and (not verdict or verdict.support != "supported" or verdict.applicability != "supported"):
            reasons.append("semantic_check_not_passed")
        if any(d not in {c.id for c in released} and not detachable(d) for d in claim.depends_on):
            reasons.append("dependency_withheld")
        if reasons:
            rejected[claim.id] = reasons
        else:
            released.append(claim)
    blocked_issues.update(i.id for i in plan.issues if not any(c.issue_id == i.id for c in released)
                          and not (coverage or {}).get(i.id, {}).get("calculation"))
    # If a later rejection invalidates an issue prerequisite, remove dependent
    # claims transitively, even if the model ordered those claims first.
    while True:
        allowed = {c.id for c in released}
        removed = [c for c in released if any(d not in allowed and not detachable(d) for d in c.depends_on)
                   or any(d in blocked_issues for i in plan.issues if i.id == c.issue_id for d in i.depends_on)]
        if not removed:
            break
        for claim in removed:
            rejected[claim.id] = ["dependency_withheld"]
            blocked_issues.add(claim.issue_id)
            released.remove(claim)
    return released, rejected
