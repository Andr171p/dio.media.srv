import { check } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import { RATE } from "../lib/config.js";
import { prepareUpload } from "../lib/media.js";

const FILE_SIZE_BYTES = Number(__ENV.FILE_SIZE_BYTES || 1024);

export const options = {
  scenarios: {
    prepare: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: "2m",
      preAllocatedVUs: 20,
      maxVUs: 100,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<200", "p(99)<500"],
    http_req_failed: ["rate<0.01"],
    checks: ["rate==1"],
    dropped_iterations: ["count==0"],
  },
};

export default function () {
  const uploadId = uuidv4();
  const response = prepareUpload(uploadId, {
    filename: `load-${uploadId}.bin`,
    sizeBytes: FILE_SIZE_BYTES,
    contentType: "application/octet-stream",
  });

  check(response, {
    "created or idempotent": (r) => r.status === 201 || r.status === 200,
  });
}
