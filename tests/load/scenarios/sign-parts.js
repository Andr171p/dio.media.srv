import { check } from "k6";

import { BATCH_SIZE, RATE, UPLOAD_ID } from "../lib/config.js";
import { signParts } from "../lib/media.js";

export const options = {
  scenarios: {
    signing: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: "3m",
      preAllocatedVUs: 50,
      maxVUs: 200,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<200", "p(99)<500"],
    http_req_failed: ["rate<0.001"],
    checks: ["rate==1"],
    dropped_iterations: ["count==0"],
  },
};

export default function () {
  if (!UPLOAD_ID) {
    throw new Error("UPLOAD_ID env is required");
  }

  const partNumbers = Array.from({ length: BATCH_SIZE }, (_, index) => index + 1);
  const response = signParts(UPLOAD_ID, partNumbers);

  check(response, {
    "status is 200": (r) => r.status === 200,
  });
}
