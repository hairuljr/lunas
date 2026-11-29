"""Which answers a person may give to an invoice the checks held. Code only.

A hold is the code's decision and normally stands until the vendor or the warehouse fixes
what is wrong. Three causes are different: the hold is not the end of the process but a
question only a person can answer.

- separate_delivery: the "duplicate" is a second delivery on the same PO -> approve
- payment_terms_shorter: the invoice asks for shorter terms than agreed -> approve, to be
  paid on the agreed terms
- resubmission: the same invoice sent again -> reject

A person may resolve a held invoice only when every one of these holds:
- every reason it was held was diagnosed by the investigation, and code confirmed every
  record each diagnosis cites (evidence_valid);
- every diagnosis maps to the same answer;
- nothing in its reasons is a security finding (those go to a person anyway, as escalate).

The model's diagnosis therefore authorizes nothing by itself: it only decides which answer
the person is offered, and only when code has checked its evidence. Paying still goes
through gapura, to the vendor master's account.
"""

from lunas.models import Decision, Issue
from lunas.pipeline.nodes.investigate import RECOMMENDED_ACTION, Action, InvestigationReport
from lunas.pipeline.nodes.route import SECURITY

RESOLUTION: dict[Action, Decision] = {
    Action.CONFIRM_SEPARATE_DELIVERY: Decision.APPROVE,
    Action.PAY_ON_AGREED_TERMS: Decision.APPROVE,
    Action.REJECT_AS_DUPLICATE: Decision.REJECT,
}


def resolutions(
    decision: Decision | None,
    answered: bool,
    reasons: list[Issue],
    investigation: InvestigationReport | None,
) -> list[Decision]:
    """The answers a person may give to this invoice now; empty when none."""
    if decision != Decision.HOLD or answered or investigation is None:
        return []
    diagnoses = investigation.diagnoses
    codes = {issue.code for issue in reasons}
    if not diagnoses or codes & SECURITY or codes - {d.issue_code for d in diagnoses}:
        return []
    if not all(d.evidence_valid for d in diagnoses):
        return []
    answers = {RESOLUTION.get(RECOMMENDED_ACTION[d.cause]) for d in diagnoses}
    return [answers.pop()] if len(answers) == 1 and None not in answers else []
