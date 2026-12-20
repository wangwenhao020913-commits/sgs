"""研究试点 ``sgs_neural``（ai-neural-pilot；工具侧，不进产品决策路径）。

票 01 只提供数据边界：标准白板、可见查询快照、完整候选与老师映射、参与者 / 代答。
网络与特征编码在票 02；正式采集 / 训练在票 03/04。

``PYTHONPATH=tools`` 不可省（与 ``ai_eval`` / ``sgs_train`` 同一条）：``.venv`` 是 editable
只指 ``src/``，漏写会 ``No module named sgs_neural``——响亮失败，不是静默打错版本。
"""

from __future__ import annotations

from .participants import (
    LearningPolicy,
    LearningReport,
    LearningSession,
    PlaceholderPolicy,
    PolicyActionError,
    outcome_label,
    run_v16_whiteboard_game,
)
from .queries import (
    Candidate,
    CandidateError,
    CandidatePool,
    PublicCandidateGroup,
    SameFaceConflictError,
    SameFaceGroup,
    SameFaceReport,
    SAME_FACE_POLICY_SEMANTIC_V1,
    SAME_FACE_POLICY_SEMANTIC_V2,
    SAME_FACE_POLICY_STRICT,
    SAME_FACE_POLICY_VERSIONS,
    TeacherMapping,
    TeacherMappingError,
    build_candidate_pool,
    canonical_action_key,
    candidate_identity_key,
    material_before_counts,
    material_signature_for_action,
    normalize_action,
    public_candidate_groups,
    public_candidates,
    resolve_teacher_action,
    same_face_equivalence_report,
    validate_same_face_policy,
)
from .snapshot import (
    SNAPSHOT_SCHEMA_VERSION,
    SnapshotError,
    SnapshotSchemaError,
    build_visible_snapshot,
    load_snapshot,
    snapshot_json,
    validate_snapshot,
)
from .whiteboard import (
    WHITEBOARD_ATTR_STREAM,
    WHITEBOARD_NAME,
    WhiteboardDeal,
    WhiteboardSeat,
    sample_whiteboard_attrs,
    whiteboard_deal,
    whiteboard_engine,
    whiteboard_rule_config,
)

__all__ = [
    "SNAPSHOT_SCHEMA_VERSION",
    "WHITEBOARD_ATTR_STREAM",
    "WHITEBOARD_NAME",
    "Candidate",
    "CandidateError",
    "CandidatePool",
    "LearningPolicy",
    "LearningReport",
    "LearningSession",
    "PlaceholderPolicy",
    "PolicyActionError",
    "PublicCandidateGroup",
    "SameFaceConflictError",
    "SameFaceGroup",
    "SameFaceReport",
    "SAME_FACE_POLICY_SEMANTIC_V1",
    "SAME_FACE_POLICY_SEMANTIC_V2",
    "SAME_FACE_POLICY_STRICT",
    "SAME_FACE_POLICY_VERSIONS",
    "SnapshotError",
    "SnapshotSchemaError",
    "TeacherMapping",
    "TeacherMappingError",
    "WhiteboardDeal",
    "WhiteboardSeat",
    "build_candidate_pool",
    "build_visible_snapshot",
    "canonical_action_key",
    "candidate_identity_key",
    "load_snapshot",
    "material_before_counts",
    "material_signature_for_action",
    "normalize_action",
    "outcome_label",
    "public_candidate_groups",
    "public_candidates",
    "resolve_teacher_action",
    "run_v16_whiteboard_game",
    "same_face_equivalence_report",
    "sample_whiteboard_attrs",
    "snapshot_json",
    "validate_same_face_policy",
    "validate_snapshot",
    "whiteboard_deal",
    "whiteboard_engine",
    "whiteboard_rule_config",
]
