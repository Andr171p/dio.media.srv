import { check } from "k6";

import { RATE } from "../lib/config.js";
import { batchGetAssets } from "../lib/media.js";

const ASSET_IDS = (__ENV.ASSET_IDS || "")
  .split(",")
  .map((value) => value.trim())
  .filter(Boolean);

export const options = {
  scenarios: {
    batch: {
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
  if (ASSET_IDS.length === 0) {
    throw new Error("ASSET_IDS env is required (comma-separated UUIDs)");
  }

  const response = batchGetAssets(ASSET_IDS);
  check(response, {
    "status is 200": (r) => r.status === 200,
  });
}
