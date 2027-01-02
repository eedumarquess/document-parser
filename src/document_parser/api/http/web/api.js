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

function sendJson(method, path, body, signal) {
  const headers = { "content-type": "application/json" };
  return request(path, json, { method, headers, body: JSON.stringify(body), signal });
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
export const reprocess = (jobId, reason, signal) => sendJson("POST", `${jobPath(jobId)}/reprocess`, { reason }, signal);
export const replay = (dlqEventId, reason, signal) =>
  sendJson("POST", `/v1/parsing/dead-letters/${encodeURIComponent(dlqEventId)}/replay`, { reason }, signal);
export const getCrop = (cropUrl, signal) => request(cropUrl, (response) => response.blob(), { signal });

const templatePath = (templateId) => `/v1/templates/${encodeURIComponent(templateId)}`;

/** No status means all of them. */
export const getTemplates = (status, signal) => request(`/v1/templates${status ? `?status=${status}` : ""}`, json, { signal });
export const getTemplate = (templateId, signal) => request(templatePath(templateId), json, { signal });
export const createTemplate = (template, signal) => sendJson("POST", "/v1/templates", template, signal);
export const saveDraft = (templateId, definition, signal) => sendJson("PUT", `${templatePath(templateId)}/draft`, definition, signal);
export const publishVersion = (templateId, version, signal) =>
  request(`${templatePath(templateId)}/versions/${version}/publish`, json, { method: "POST", signal });
export const archiveTemplate = (templateId, signal) => request(`${templatePath(templateId)}/archive`, json, { method: "POST", signal });
export const classifyText = (text, signal) => sendJson("POST", "/v1/templates/classify", { text }, signal);
