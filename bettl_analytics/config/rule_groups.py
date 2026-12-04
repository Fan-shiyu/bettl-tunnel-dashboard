"""Rule groups for Topic B: ProRail safety rules that only fire when several components fail.

Thresholds are ProRail's rules (IW-OAW workbook, dim_rule). They are copied here as
configuration with the workbook rule ids as evidence and are never tuned.
Members are resolved from dim_object at run time (see queries/topic_b.py::_members).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RuleGroup:
    id: str
    label: str
    rule_type: str            # count | consecutive | distance
    threshold: int            # count: unavailable members that fire the rule; consecutive: run length; distance: metres
    threshold_text: str       # plain English
    rule_ids: tuple[str, ...]
    rule_object_keys: tuple[str, ...]
    object_classes: tuple[str, ...]
    member_filter: str        # SQL predicate on dim_object o, documented as resolution evidence
    segment_by: str | None = None   # column that splits members into independent segments
    expected_members: int | None = None
    status: str = "built"     # built | variant | not_testable (may be revised at resolution)
    second_threshold: int | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)


RULE_GROUPS: tuple[RuleGroup, ...] = (
    RuleGroup("RG-1", "Tube 1 ventilation", "count", 3, "3 or more of the tube's fans unavailable",
              ("RULE-4",), ("*T.10=JLA100",), ("physical_fan",),
              "o.object_class = 'physical_fan' AND o.tube = '1'", expected_members=16),
    RuleGroup("RG-2", "Tube 2 ventilation", "count", 3, "3 or more of the tube's fans unavailable",
              ("RULE-14",), ("*T.20=JLA200",), ("physical_fan",),
              "o.object_class = 'physical_fan' AND o.tube = '2'", expected_members=16),
    RuleGroup("RG-3", "Smoke hatches", "count", 2, "2 or more smoke hatches cannot open (more than 25% of them)",
              ("RULE-26",), ("*T.91=JLB000",), ("smoke_hatch",),
              "o.object_class = 'smoke_hatch'", expected_members=4),
    RuleGroup("RG-4", "Manual fire call points", "count", 2, "2 or more manual fire call points on one platform unavailable",
              ("RULE-27", "RULE-28"), ("*T.92=EHA092-EA001",), ("manual_call_point",),
              "o.object_class = 'manual_call_point'", segment_by="building_part",
              notes=("The data has one manual call point object per platform, so the number of unavailable call points on a platform cannot exceed 1.",)),
    RuleGroup("RG-5a", "Train standstill detection (detectors)", "consecutive", 4,
              "more than 3 consecutive standstill detectors in one track unavailable",
              ("RULE-8", "RULE-9", "RULE-17", "RULE-19"), ("*T.11=CSA110", "*T.12=CSA120", "*T.21=CSA210", "*T.22=CSA220"),
              ("train_detector",), "o.object_class = 'train_detector' AND regexp_matches(o.tag_code, '-CS[0-9]+$')",
              segment_by="building_part", status="variant",
              notes=("The workbook says 'treinstilstand detectoren' (standstill detectors). The data holds numbered train detectors (CS) and numbered standstill detection points (H); both are computed.",)),
    RuleGroup("RG-5b", "Train standstill detection (detection points)", "consecutive", 4,
              "more than 3 consecutive standstill detection points in one track unavailable",
              ("RULE-8", "RULE-9", "RULE-17", "RULE-19"), ("*T.11=CSA110", "*T.12=CSA120", "*T.21=CSA210", "*T.22=CSA220"),
              ("train_standstill_detection",), "o.object_class = 'train_standstill_detection' AND regexp_matches(o.tag_code, '-H[0-9]+$')",
              segment_by="building_part", status="variant"),
    RuleGroup("RG-6", "Escape route lighting", "distance", 150,
              "escape route lighting fully out over 150 metres (repair warning) or 300 metres (closure)",
              ("RULE-3", "RULE-13"), ("*T.10=EKE100", "*T.20=EKE200"), ("lighting_group",),
              "o.object_class = 'lighting_group' AND o.tube IN ('1', '2')", segment_by="tube",
              status="variant", second_threshold=300,
              notes=("Hypothesis: a kilometre position is dark when all lighting groups at that position are unavailable; each position covers the stretch up to halfway to its neighbours. Headroom counts the extra dark positions needed to reach 150 metres of contiguous darkness.",)),
)

GROUPS = {group.id: group for group in RULE_GROUPS}
DEFAULT_GROUP = "RG-1"
