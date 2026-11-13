"""Lay out released claims as the answer text, without writing any new legal conclusion.

Only claims that passed claim_checks reach here. This module orders them by the question's requests,
groups them by issue, and adds the shared notes (source scope, version, inputs still needed) once.
"""
import itertools
import re

from app.services.claim_checks import current_version_note, version_undetermined
from app.services.evidence import is_official


def successful_tools(claims, context):
    available = {c.issue_id for c in claims}
    success = set()
    for issue in context.plan.issues:
        state = context.coverage.get(issue.id, {})
        if any(dep not in available for dep in issue.depends_on):
            continue
        if (state.get("calculation") or issue.kind == "exact_lookup" and any(
            r.id in state.get("evidence_ids", []) and is_official(r) for r in context.records
        )) and state.get("status") != "failed":
            available.add(issue.id)
            success.add(issue.id)
    return success


DATE_INPUT = "거래·사건의 적용 시점"
UNSPECIFIED_SCOPE = "거래 시점이 제시되지 않아, 확보한 법령 자료 기준의 일반적·조건부 설명입니다. 실제 적용 시점은 확인이 필요합니다."


def states_general_scope(claim):
    """The answer already says it rests on the retrieved text, not on an event date."""
    return claim.kind == "source_summary" or UNSPECIFIED_SCOPE in claim.conditions


def law_label(law):
    """Tax names drop the trailing 법 (소득세법 → 소득세); procedural laws keep it (국세기본법)."""
    if law == "ALL":
        return "사실관계"
    return law.removesuffix("법") if law.endswith("세법") else law


def requested_inputs(context, claims):
    """Inputs worth asking the user for, matching what the answer itself already says.

    With nothing released the cause is evidence, not a date. When the released text
    already states it is a general explanation of the retrieved law, asking again for
    a date only repeats that notice.
    """
    no_date_prompt = not claims or any(states_general_scope(claim) for claim in claims)
    return [value for value in context.plan.missing_inputs if not (value == DATE_INPUT and no_date_prompt)]


def _grams(text):
    compact = re.sub(r"[\s*#>\-.,·]+", "", text)
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def _overlap(first, second):
    one, two = _grams(first), _grams(second)
    return len(one & two) / len(one | two) if one and two else 0.0


def repeat_diagnostics(claims, text_threshold=0.3, condition_threshold=0.8):
    """Released claims that repeat each other. Diagnostic only: nothing is dropped.

    Character overlap cannot prove two sentences mean the same, and a condition that
    differs by a phrase may matter, so this feeds measurement, never the release.
    """
    text, conditions = [], []
    for first, second in itertools.combinations(claims, 2):
        score = _overlap(first.text, second.text)
        if score >= text_threshold:
            text.append({"claims": [first.id, second.id], "similarity": round(score, 2)})
    seen = [(c.id, value) for c in claims for value in c.conditions]
    for (first_id, first), (second_id, second) in itertools.combinations(seen, 2):
        if first_id != second_id and first != second and _overlap(first, second) >= condition_threshold:
            conditions.append({"claims": [first_id, second_id], "similarity": round(_overlap(first, second), 2)})
        elif first_id != second_id and first == second:
            conditions.append({"claims": [first_id, second_id], "similarity": 1.0})
    return {"text": text, "conditions": conditions}


def distinct_sources(records):
    """One entry per stored source. Different retrieval paths format the same DB row
    with different headers, which gives it another evidence ID but not another source."""
    seen, kept = set(), []
    for record in records:
        key = record.version_id or record.id
        if key not in seen:
            seen.add(key)
            kept.append(record)
    return kept


def cited_passages(source, claims, records):
    """The exact passages of this source that released claims quote, in text order.

    Every quote already passed the integrity check against the stored original, so the
    panel can show what each statement rests on without any new generated text.
    """
    key = source.version_id or source.id
    same = {r.id for r in records if (r.version_id or r.id) == key}
    quotes = {c.quote for claim in claims for c in claim.citations if c.evidence_id in same and c.quote}
    return sorted(quotes, key=lambda quote: (source.text.find(quote) % (len(source.text) + 1), quote))


def common_subject(plan):
    """The one subject every analysis issue shares; headings need not repeat it (same rule as the panel)."""
    issues = [i for i in plan.issues if i.kind == "analysis"]
    subjects = {i.subject.strip() for i in issues}
    return subjects.pop() if len(issues) > 1 and len(subjects) == 1 else ""


def subject_label(subject, text):
    """A bare letter is a company only when the user wrote it so (A회사/A사)."""
    if re.fullmatch(r"[A-Z]", subject) and re.search(r"(?<![A-Za-z])" + subject + r"(?:[가-힣]{0,8}회사|사)", text):
        return subject + "회사"
    return subject


DETACHED_NOTE = "선행 판단은 근거 표기 확인을 통과하지 못해 표시하지 않았으며, 이 설명은 적힌 조건을 전제로 한 독립된 설명입니다."


def render_claims(claims, context):
    sections = []
    unresolved = []
    historical_scope = any(version_undetermined(c, context) for c in claims)
    asked = " ".join(issue.request_quote for issue in context.plan.issues)
    tool_ids = successful_tools(claims, context)

    def section_title(issue):
        if len(context.plan.issues) <= 1:
            return ""
        law = law_label(issue.law)
        if issue.law == '소득세법' and '양도' in issue.question:
            law = '양도소득세'
        elif issue.law == '소득세법' and '금융' in issue.question:
            law = '금융소득 종합과세'
        subject = subject_label(issue.subject, asked) + ' ' if re.fullmatch(r'[A-Z]', issue.subject) else ''
        return f"### {subject}{law}\n\n"

    for issue in context.plan.issues:
        if issue.kind == "exact_lookup" and issue.id in tool_ids:
            ids = context.coverage.get(issue.id, {}).get("evidence_ids", [])
            sources = [r for r in context.records if r.id in ids and is_official(r)]
            if sources:
                sections.append("\n\n".join(f"{r.law_name} {r.reference}\n\n{r.text}" for r in sources))
                continue
        calculation = context.coverage.get(issue.id, {}).get("calculation")
        if calculation and issue.id in tool_ids:
            # The same conclusion-and-table layout as a single calculation question.
            title = section_title(issue)
            if title and calculation.get("tax_type"):
                title = f"### {calculation['tax_type']} 계산\n\n"   # 법 이름보다 계산한 세목 이름이 맞다
            sections.append(title + calculation.get("answer", calculation["context"])
                            + "\n\n사용자 입력을 대조한 참고 계산입니다. 법적 적용 요건은 별도 확인이 필요합니다.")
            continue
        rows = [c for c in claims if c.issue_id == issue.id]
        if not rows:
            unresolved.append(issue)
            continue
        # Lead with the supported rule; put document checks and unresolved
        # secondary consequences after the explanation they qualify.
        rows.sort(key=lambda c: 0 if c.kind in {"legal", "source_summary"} else 1)
        title = section_title(issue)
        body = "\n\n".join(c.text for c in rows)
        conditions = list(dict.fromkeys(condition for c in rows for condition in c.conditions
                                        if condition and condition not in body
                                        and not (historical_scope
                                                 and re.search(r'20\d{2}.*(?:적용|시행|법령)', condition))))
        if any(key not in {c.id for c in claims} for c in rows for key in c.depends_on):
            conditions.append(DETACHED_NOTE)
        if conditions:
            body += "\n\n확인할 조건: " + "; ".join(conditions)
        sections.append(title + body)
    if unresolved:
        labels = list(dict.fromkeys((subject_label(i.subject, asked) + ' ' if re.fullmatch(r'[A-Z]', i.subject) else '')
                                    + law_label(i.law)
                                    for i in unresolved))
        details = list(dict.fromkeys(context.coverage.get(i.id, {}).get('message', '')
                                     for i in unresolved if context.coverage.get(i.id, {}).get('message')))
        sections.append("### 아직 확인되지 않은 부분\n\n" + ', '.join(labels) +
                        "에 필요한 근거 또는 적용 조건을 확인하지 못해 판단을 보류합니다." +
                        ("\n\n" + " ".join(details) if details else ""))
    if historical_scope:
        sections.append("적용 시점: 질문의 사건 연도에 적용되는 법령 버전과 부칙은 아직 확인되지 않았습니다. "
                        "실제 거래일과 당시 시행본을 대조해야 합니다.")
    elif note := current_version_note(claims, context):
        sections.append(note)
    if inputs := requested_inputs(context, claims):
        sections.append("추가 확인 사항: " + "; ".join(inputs))
    return "\n\n".join(sections)


def order_claims_for_display(claims, query):
    """Follow exact, unique question anchors without moving dependencies later."""
    def position(claim):
        anchor = claim.question_part.strip()
        return query.index(anchor) if len(anchor) >= 2 and query.count(anchor) == 1 else len(query)

    pending = sorted(claims, key=position)
    local_ids = {claim.id for claim in pending}
    placed, ordered = set(), []
    while pending:
        ready = next((claim for claim in pending
                      if all(dep not in local_ids or dep in placed for dep in claim.depends_on)), None)
        if ready is None:
            # Display metadata must never drop a verified statement.
            return list(claims)
        ordered.append(ready)
        placed.add(ready.id)
        pending.remove(ready)
    return ordered


def render_structured_answer(claims, context, query=""):
    """Arrange released claims without generating any new legal conclusions."""
    if any(issue.kind != "analysis" for issue in context.plan.issues):
        return render_claims(claims, context)

    def label(issue):
        law = law_label(issue.law)
        if issue.law == "소득세법" and "양도" in issue.question:
            law = "양도소득세"
        elif issue.law == "소득세법" and "금융" in issue.question:
            law = "금융소득 종합과세"
        subject = "" if issue.subject.strip() == common_subject(context.plan) else subject_label(issue.subject.strip(), query)
        subject = subject + " · " if subject else ""
        return subject + law

    items = {}
    for line in query.splitlines():
        match = re.fullmatch(
            r"\s*(?:(?:[-*•]|\d+[.)])\s+)?([^:：.!?\n]{2,30}?)\s*[:：]?\s+"
            r"(\d[\d,]*(?:억|만)?\s*원)\s*", line)
        if match:
            items[match.group(1).strip()] = match.group(2).strip()

    def item_claim(claim):
        if not items:
            return None
        heading = re.match(r"^([^:：\n]{2,30})[:：]\s*(.+)", claim.text, re.S)
        if heading:
            title = heading.group(1).strip()
            for name, amount in items.items():
                if title in {name, f"{name} {amount}"}:
                    return name, heading.group(2).strip()
        return None

    unspecified_scope = UNSPECIFIED_SCOPE
    source_scope = any(c.kind == "source_summary" or unspecified_scope in c.conditions for c in claims)
    historical_scope = any(version_undetermined(c, context) for c in claims)

    def common_scope_condition(condition):
        # Only standalone, generic notices have an equivalent shared footer.
        # A named tax, factual requirement, or rule containing '원문' stays local.
        if not source_scope:
            return False
        if condition == unspecified_scope:
            return True
        year = r"(?:\d{4}년(?:도)?(?:\s*귀속)?|사건\s*연도(?:의)?|해당\s*연도(?:의)?|질문의\s*거래·사건\s*연도에)"
        scope = r"(?:확보한|제공된|인용한)\s*(?:법령\s*)?원문\s*기준(?:의\s*설명)?(?:입니다)?"
        temporal = (rf"(?:{year}|거래(?:·사건)?\s*(?:시점|연도)(?:에|의)?|실제\s*거래\s*시점의)\s*(?:당시\s*)?"
                    r"(?:적용(?:되는)?\s*(?:법령\s*)?(?:버전|여부)?|이\s*(?:기준|규정)이\s*적용되는지)(?:은|는|가|이)?\s*"
                    r"(?:미확정|미확인|별도\s*확인(?:해야\s*|이\s*)?(?:필요)?|확인(?:이)?\s*필요)"
                    r"(?:입니다|합니다|하다)?")
        undated = r"(?:거래·사건의\s*적용\s*시점이\s*제시되지\s*않아\s*)?"
        return re.fullmatch(rf"\s*(?:{scope}(?:이며\s*,?\s*{undated}{temporal})?|{temporal})[.!]?\s*", condition) is not None

    shown = {c.id for c in claims}

    def local_conditions(claim):
        values = [value for value in claim.conditions
                  if value and value not in claim.text and not common_scope_condition(value)]
        if any(key not in shown for key in claim.depends_on):
            values.append(DETACHED_NOTE)
        return list(dict.fromkeys(values))

    def display_text(claim):
        conditions = local_conditions(claim)
        return claim.text + ("\n\n**판단 조건:** " + "; ".join(conditions) if conditions else "")

    def prose(text, *, allow_heading=False):
        heading = re.match(r"^([^:：.!?*#\n]{2,40})[:：]\s*(.+)", text, re.S)
        if heading:
            if allow_heading and (len(text) > 260 or "\n\n" in text):
                return f"### {heading.group(1).strip()}\n\n{heading.group(2).strip()}"
            return f"**{heading.group(1).strip()}:** {heading.group(2).strip()}"
        return text

    def grouped_prose(texts):
        # Group only adjacent, identical labels. Keep every explanation and
        # qualifier verbatim; never infer that similar legal claims are equal.
        blocks = []
        previous_title = None
        for text in texts:
            heading = re.match(r"^([^:：.!?*#\n]{2,40})[:：]\s*(.+)", text, re.S)
            title = heading.group(1).strip() if heading else None
            if title is not None and title == previous_title:
                blocks[-1] += "\n\n" + heading.group(2).strip()
            else:
                blocks.append(text)
            previous_title = title
        return blocks

    sections, practical, pending_checks, unresolved = [], [], [], []
    rows_by_issue = {issue.id: order_claims_for_display(
        [claim for claim in claims if claim.issue_id == issue.id], query) for issue in context.plan.issues}
    # A conclusion is already a checked claim. Never synthesize a new summary,
    # promote facts/guidance, or move a dependent conclusion before its premise.
    lead = []
    for issue in context.plan.issues:
        candidate = next((claim for claim in rows_by_issue[issue.id]
                          if claim.presentation_role == "conclusion"
                          and claim.kind in {"legal", "source_summary", "document"}
                          and not claim.depends_on), None)
        if candidate:
            lead.append((issue, candidate))
    lead_ids = {claim.id for _, claim in lead}
    substantive_count = sum(c.kind != "guidance" for c in claims)
    professional_layout = bool(lead and (len(context.plan.issues) > 1 or substantive_count >= 3))
    if lead:
        lead_text = "\n\n".join(
            (f"**{label(issue)}**\n\n" if len(lead) > 1 else "") + prose(display_text(claim))
            for issue, claim in lead)
        sections.append(("## 핵심 판단\n\n" if professional_layout else "") + lead_text)
    for issue in context.plan.issues:
        rows = rows_by_issue[issue.id]
        if not rows:
            unresolved.append(issue)
            continue
        substantive = [claim for claim in rows if claim.kind != "guidance" and claim.id not in lead_ids]
        advice = [claim for claim in rows if claim.kind == "guidance"]
        item_rows = [(claim, item_claim(claim)) for claim in substantive if item_claim(claim)]
        grouped = {}
        for claim, (name, explanation) in item_rows:
            conditions = local_conditions(claim)
            grouped.setdefault(name, []).append(explanation + (
                " **판단 조건:** " + "; ".join(conditions) if conditions else ""))
        item_positions = [index for index, claim in enumerate(substantive) if item_claim(claim)]
        use_table = (2 <= len(grouped) <= 8
                     and all(len(" ".join(parts)) <= 300 and all("\n" not in part for part in parts)
                             for parts in grouped.values())
                     and item_positions == list(range(item_positions[0], item_positions[-1] + 1)))
        body = []

        def render_prose(rows):
            # A procedural role adds navigation, not a new instruction or fact.
            groups = []
            for claim in rows:
                role = claim.presentation_role if claim.presentation_role in {"procedure", "checklist"} else "explanation"
                if not groups or groups[-1][0] != role:
                    groups.append((role, []))
                groups[-1][1].append(display_text(claim))
            blocks, previous_role = [], None
            for role, texts in groups:
                rendered = [prose(text, allow_heading=True) for text in grouped_prose(texts)]
                # Prefer an already supported, specific topic over stacking two
                # headings at the same level with no explanation between them.
                if rendered and not re.match(r"#{2,3}\s", rendered[0]):
                    if role in {"procedure", "checklist"}:
                        blocks.append("### " + {"procedure": "신고·처리 절차", "checklist": "준비 자료"}[role])
                    elif previous_role in {"procedure", "checklist"}:
                        blocks.append("### 판단 기준과 예외")
                blocks.extend(rendered)
                previous_role = role
            return blocks

        if use_table:
            before = substantive[:item_positions[0]]
            after = substantive[item_positions[-1] + 1:]
            body.extend(render_prose(before))
            body.append("| 항목 | 금액 | 판단 |\n| --- | ---: | --- |\n" + "\n".join(
                "| " + name.replace("|", "\\|") + " | " + items[name] + " | " +
                " ".join(dict.fromkeys(explanations)).replace("|", "\\|").replace("\n", " ") + " |"
                for name, explanations in grouped.items()))
            body.extend(render_prose(after))
        else:
            body.extend(render_prose(substantive))
        if body:
            title = f"## {label(issue)}\n\n" if len(context.plan.issues) > 1 else (
                "## 항목별 검토\n\n" if use_table and not before else (
                    "## 판단 근거\n\n" if professional_layout else ""))
            sections.append(title + "\n\n".join(body))
        practical.extend(grouped_prose(display_text(claim) for claim in advice))
        missing_items = [name for name in items if not any(name in claim.text for claim in rows)]
        if missing_items:
            pending_checks.append(f"{label(issue)}에서 별도 판단을 확인하지 못한 항목: " + ", ".join(missing_items))

    used = {citation.evidence_id for claim in claims for citation in claim.citations}
    sources = [record for record in context.records if record.id in used and is_official(record)]
    references = {}
    for record in sources:
        # An archived version keeps its own entry: it is a different text from the current one.
        refs = references.setdefault(record.law_name, [])
        if (record.reference, record.location) not in refs:
            refs.append((record.reference, record.location))
    if unresolved:
        pending_checks.append(", ".join(label(issue) for issue in unresolved) +
                         "에 필요한 근거 또는 적용 조건을 확인하지 못해 해당 판단을 보류합니다.")
    pending_checks.extend(value for value in requested_inputs(context, claims)
                     if not (source_scope and value == DATE_INPUT))
    if not professional_layout:
        practical.extend(pending_checks)
        pending_checks = []
    if practical:
        heading = ("## 실무 확인 사항" if professional_layout else (
            "## 추가로 확인할 사항" if len(context.plan.issues) > 1 or len(practical) > 2 else "**추가로 확인할 사항**"))
        blocks = []
        for value in dict.fromkeys(practical):
            # Keep an existing procedure/checklist intact instead of adding
            # another bullet around it. Paragraph advice becomes one list item.
            if re.search(r"(?m)^\s*(?:[-*+] |\d+[.)] )", value):
                blocks.append(value)
            else:
                blocks.append("- " + prose(value).replace("\n", "\n  "))
        sections.append(heading + "\n\n" + "\n\n".join(blocks))
    if pending_checks:
        sections.append("## 추가 확인이 필요한 부분\n\n" + "\n\n".join(
            "- " + prose(value).replace("\n", "\n  ") for value in dict.fromkeys(pending_checks)))
    if references:
        def source_link(law, entry):
            reference, location = entry
            if location:
                # No "[법률]" marker: the web turns that into a current-law viewer link,
                # which would show today's text for an archived version.
                return f"{law} {reference} ({location})"
            category = next(r.category for r in sources if r.law_name == law and r.reference == reference)
            # Official DB types differ from the Markdown citation/viewer labels.
            category = {"대통령령": "시행령", "총리령": "시행규칙", "부령": "시행규칙"}.get(category, category)
            return f"[{category}] {law} {reference}"
        sections.append("**확인한 근거**\n\n" + "\n".join(
            "- " + " · ".join(source_link(law, entry) for entry in refs) for law, refs in references.items()))
    if historical_scope:
        sections.append("> **적용 시점:** 질문의 사건 연도에 적용되는 법령 버전과 부칙은 아직 확인되지 않았습니다. "
                        "실제 거래일과 당시 시행본을 대조해야 합니다.")
    elif note := current_version_note(claims, context):
        sections.append(note)
    elif source_scope:
        sections.append("> **법령 적용:** 위 설명은 확보한 법령 원문 기준입니다. 실제 거래 시점의 시행본과 적용 요건은 별도 확인해야 합니다.")
    return "\n\n".join(sections) if sections else render_claims(claims, context)
