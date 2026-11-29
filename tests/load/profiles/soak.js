export const options = {
  scenarios: {
    soak: {
      executor: "constant-arrival-rate",
      rate: 25,
      timeUnit: "1s",
      duration: "1h",
      preAllocatedVUs: 30,
      maxVUs: 100,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<300"],
    http_req_failed: ["rate<0.01"],
    dropped_iterations: ["count==0"],
  },
};
