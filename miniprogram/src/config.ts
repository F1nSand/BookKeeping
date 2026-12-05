export const API_BASE_URL = "http://127.0.0.1:8000/api/v1";

export const API_TRANSPORT: { mode: "cloud" | "local" } = { mode: "cloud" };
export const CLOUD_ENV_ID = "prod-bk-d2gie9nrs6dcfa622";
export const CLOUD_SERVICE = "quick-bookkeeping";
export const API_PREFIX = "/api/v1";

export const API_STORAGE_NAMESPACE = API_TRANSPORT.mode === "cloud"
  ? `mysql8:cloud:${CLOUD_ENV_ID}:${CLOUD_SERVICE}`
  : `mysql8:local:${API_BASE_URL}`;
