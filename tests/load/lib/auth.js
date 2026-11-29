import { authHeaders } from "./config.js";

export function mediaHeaders() {
  return authHeaders();
}
