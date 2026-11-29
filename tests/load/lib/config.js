export const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8000";
export const TOKEN = __ENV.TOKEN || "load-test-token";
export const NAMESPACE = __ENV.NAMESPACE || "load-tests";
export const UPLOAD_ID = __ENV.UPLOAD_ID || "";
export const ASSET_IDS = (__ENV.ASSET_IDS || "")
  .split(",")
  .map((value) => value.trim())
  .filter(Boolean);
export const BATCH_SIZE = Number(__ENV.BATCH_SIZE || 25);
export const RATE = Number(__ENV.RATE || 10);
export const DURATION = __ENV.DURATION || "2m";

export function authHeaders() {
  return {
    Authorization: `Bearer ${TOKEN}`,
    "Content-Type": "application/json",
    "X-Media-Namespace": NAMESPACE,
  };
}
