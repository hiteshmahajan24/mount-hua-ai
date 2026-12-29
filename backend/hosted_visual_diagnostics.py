"""Only fixed, non-content diagnostic categories may cross worker/ledger/API boundaries."""
from hosted_story_art import ArtError

CODES=frozenset({
    'visual_index_missing','visual_index_invalid','visual_index_unavailable','visual_model_revision_invalid',
    'visual_plan_missing','visual_plan_invalid','visual_plan_unapproved','visual_plan_storage_failure',
    'visual_audio_revision_invalid','visual_references_unapproved','visual_reference_invalid',
    'planner_unavailable','planner_cooldown','planner_attempt_reserved','planner_attempt_already_used',
    'planner_provider_429','planner_provider_503','planner_provider_denied','planner_provider_unavailable',
    'planner_response_invalid','planner_transport_failure','planner_attempt_failed','visual_input_invalid',
    'planner_validation_shape','planner_validation_evidence','planner_validation_prompt','planner_validation_source_echo','planner_validation_semantic','planner_validation_scene_count','planner_validation_reference_region','planner_checkpoint_invalid','planner_checkpoint_reserved','planner_checkpoint_storage_failure',
})
PROVIDER_CODES=frozenset(c for c in CODES if c.startswith(('planner_provider_','planner_validation_','planner_checkpoint_')) or c in ('planner_response_invalid','planner_transport_failure','planner_attempt_failed'))
class VisualInputIssue(ArtError):
    def __init__(self,code):
        self.code=code if code in CODES else 'visual_input_invalid'
        super().__init__(self.code)
    @property
    def phase(self):return 'waiting_approved_references' if self.code in ('visual_references_unapproved','visual_reference_invalid') else 'waiting_approved_visual_inputs'
