// Calls to the API. Nothing is kept: answers hold health data, so the browser cache is skipped.

const ROLE_KEY = "papel";

export function currentRole() {
  return sessionStorage.getItem(ROLE_KEY) === "OPERATOR" ? "OPERATOR" : "OWNER";
}

export function changeRole(role) {
  sessionStorage.setItem(ROLE_KEY, role);
  window.dispatchEvent(new Event("rolechange"));
}

export class ApiError extends Error {
  /** status 0: the API did not answer. */
  constructor(status, body = {}, traceId = null) {
    super(body.message ?? "");
    this.status = status;
    this.code = body.errorCode ?? null;
    this.metadata = body.metadata ?? {};
    this.traceId = traceId;
  }
}

async function request(path, read, { signal, headers, ...options } = {}) {
  let response;
  try {
    response = await fetch(path, {
      ...options,
      signal,
      cache: "no-store",
      headers: { ...headers, "x-role": currentRole() },
    });
    if (response.ok) return await read(response);
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(0);
  }
  // Something between the browser and the API may answer with a page instead of JSON.
  const body = await response.json().catch(() => ({}));
  throw new ApiError(response.status, body ?? {}, response.headers.get("x-trace-id"));
}

const json = (response) => response.json();
const jobPath = (jobId) => `/v1/parsing/jobs/${encodeURIComponent(jobId)}`;

export function submitDocument({ file, templateId, forceReprocess }, signal) {
  const body = new FormData();
  body.append("file", file, file.name);
  if (templateId) body.append("templateId", templateId);
  if (forceReprocess) body.append("forceReprocess", "true");
  return request("/v1/parsing/jobs", json, { method: "POST", body, signal });
}

function postReason(path, reason, signal) {
  const headers = { "content-type": "application/json" };
  return request(path, json, { method: "POST", headers, body: JSON.stringify({ reason }), signal });
}

/** One page, newest first. No statuses means all of them. */
export function getJobs({ statuses, cursor }, signal) {
  const query = new URLSearchParams(statuses.map((status) => ["status", status]));
  if (cursor) query.set("cursor", cursor);
  return request(`/v1/parsing/jobs?${query}`, json, { signal });
}

export const getJob = (jobId, signal) => request(jobPath(jobId), json, { signal });
export const getResult = (jobId, signal) => request(`${jobPath(jobId)}/result`, json, { signal });
export const getContext = (jobId, signal) => request(`/v1/ops/jobs/${encodeURIComponent(jobId)}/context`, json, { signal });
export const reprocess = (jobId, reason, signal) => postReason(`${jobPath(jobId)}/reprocess`, reason, signal);
export const replay = (dlqEventId, reason, signal) =>
  postReason(`/v1/parsing/dead-letters/${encodeURIComponent(dlqEventId)}/replay`, reason, signal);
export const getCrop = (cropUrl, signal) => request(cropUrl, (response) => response.blob(), { signal });
export const getActiveTemplates = (signal) => request("/v1/templates?status=ACTIVE", json, { signal });
