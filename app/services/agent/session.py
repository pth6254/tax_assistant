"""What one agent question has gathered: evidence records, calculations and the calls that produced them.

The ledger is the agent's only source of citable material. A final answer may cite an evidence id or a
calculation id only if a tool put it here, so the release checks see the same records as in the workflow.
"""
from dataclasses import dataclass, field
from datetime import date

from app.services.evidence import EvidenceContext, context_from_records, digest


@dataclass
class ToolCall:
    tool: str
    arguments: dict
    status: str
    error_code: str | None = None


@dataclass
class AgentSession:
    user_id: str
    query: str
    history: list = field(default_factory=list)
    today: date = field(default_factory=date.today)
    records: dict = field(default_factory=dict)        # evidence id -> EvidenceRecord
    calculations: dict = field(default_factory=dict)   # calculation id -> CalcRun
    calls: list = field(default_factory=list)          # ToolCall, in order
    # Once a user document has entered the session, no tool may send anything outside (web lookups):
    # the document's text could otherwise steer what is sent.
    saw_user_documents: bool = False
    outside_laws: set = field(default_factory=set)     # laws outside the database read from the official API
    interpretations: dict = field(default_factory=dict)   # case number -> the official search hit that listed it
    interpretation_searches: int = 0
    interpretation_reads: int = 0                      # replies read from the official API (stored ones are free)
    read: list = field(default_factory=list)           # evidence ids a tool read in full, in order (composed mode)

    def add_records(self, records):
        added = []
        for record in records:
            if record.id not in self.records:
                self.records[record.id] = record
            added.append(self.records[record.id])
        return added

    def add_calculation(self, run):
        key = "C" + digest(f"{run.tool}:{sorted(run.params.items())}")[:12]
        self.calculations[key] = run
        return key

    def context(self) -> EvidenceContext:
        """The gathered records in the shape the claim checks and the judge read."""
        return context_from_records(self.records.values())

    def repeated(self, tool: str, arguments: dict) -> int:
        """How many earlier calls had exactly this tool and these arguments (a timed-out call may be retried)."""
        return sum(call.tool == tool and call.arguments == arguments and call.status != "timeout"
                   for call in self.calls)
