import { check } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

import { RATE, UPLOAD_ID } from "../lib/config.js";
import { batchGetAssets, prepareUpload, signParts } from "../lib/media.js";

const ASSET_IDS = (__ENV.ASSET_IDS || "")
  .split(",")
  .map((value) => value.trim())
  .filter(Boolean);

export const options = {
  scenarios: {
    mixed: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: "3m",
      preAllocatedVUs: 40,
      maxVUs: 200,
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.02"],
    dropped_iterations: ["count==0"],
  },
};

export default function () {
  const roll = Math.random();

  if (roll < 0.4) {
    const response = prepareUpload(uuidv4(), {
      filename: "mixed.bin",
      sizeBytes: 2048,
      contentType: "application/octet-stream",
    });
    check(response, { "prepare ok": (r) => r.status === 201 || r.status === 200 });
    return;
  }

  if (roll < 0.7 && UPLOAD_ID) {
    const response = signParts(UPLOAD_ID, [1, 2, 3, 4, 5]);
    check(response, { "sign ok": (r) => r.status === 200 });
    return;
  }

  if (ASSET_IDS.length > 0) {
    const response = batchGetAssets(ASSET_IDS);
    check(response, { "batch ok": (r) => r.status === 200 });
  }
}
