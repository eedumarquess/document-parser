def build_compatibility_key(
    *, hash: str, requested_mode: str, pipeline_version: str, output_version: str
) -> str:
    """Idempotency/reuse token used only to look up results that can be reused.

    Document classification (ADR 0001) must never become part of it: a reused result carries the
    classification snapshot of its source job, and forceReprocess classifies again.
    """
    return ":".join((hash, requested_mode, pipeline_version, output_version))
