export const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
export const TOKEN = __ENV.TOKEN || "";
export const NAMESPACE = __ENV.NAMESPACE || "load-tests";
export const UPLOAD_ID = __ENV.UPLOAD_ID || "";
export const BATCH_SIZE = Number(__ENV.BATCH_SIZE || 25);
export const RATE = Number(__ENV.RATE || 50);

export function authHeaders() {
  return {
    Authorization: `Bearer ${TOKEN}`,
    "Content-Type": "application/json",
    "X-Media-Namespace": NAMESPACE,
  };
}
