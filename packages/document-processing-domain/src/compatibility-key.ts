export class CompatibilityKey {
  public static build(input: {
    hash: string;
    requestedMode: string;
    pipelineVersion: string;
    outputVersion: string;
  }): string {
    // CompatibilityKey is strictly an idempotency/reuse token for result lookup.
    // Document classification (ADR 0001) must never become part of it: a reused result
    // carries the classification snapshot of its source job, and forceReprocess reclassifies.
    return [input.hash, input.requestedMode, input.pipelineVersion, input.outputVersion].join(':');
  }
}
