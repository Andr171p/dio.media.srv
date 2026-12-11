import { sleep } from "k6";

/**
 * Poll with exponential backoff to cut HTTP noise under load.
 * @param {() => boolean} done
 * @param {{ deadlineMs: number, initialSec?: number, maxSec?: number }} opts
 */
export function pollUntil(done, { deadlineMs, initialSec = 0.25, maxSec = 2.0 }) {
  let delay = initialSec;
  while (Date.now() < deadlineMs) {
    if (done()) {
      return true;
    }
    const remaining = (deadlineMs - Date.now()) / 1000;
    if (remaining <= 0) {
      break;
    }
    sleep(Math.min(delay, maxSec, remaining));
    delay = Math.min(maxSec, delay * 1.6);
  }
  return done();
}
