from ..kernel.records import TemplateChoice


def build_compatibility_key(
    *,
    hash: str,
    requested_mode: str,
    pipeline_version: str,
    output_version: str,
    template: TemplateChoice | None,
) -> str:
    """Idempotency/reuse token used only to look up results that can be reused.

    The template is part of it only when chosen in the submission (ADR 0004): another version reads
    the document again. The classification of the text (ADR 0001) must never become part of it: a
    reused result carries the snapshot of its source job, and forceReprocess classifies again.
    """
    parts = [hash, requested_mode, pipeline_version, output_version]
    if template is not None:
        parts += [template.template_id, str(template.template_version)]
    return ":".join(parts)
