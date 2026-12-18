// The order a render request is handled in, with the render itself passed in so
// the ordering can be tested without Chrome. The rule it exists for: the
// one-at-a-time lock is taken only once a body is fully read and has passed
// every check. A client that trickles its body, or never finishes it, holds
// nothing but its own request, and that only until the deadline.
import { guard, prepare, Refusal } from "./request.mjs";

/**
 * @param {import("node:http").ServerResponse} res
 * @param {number} status
 * @param {unknown} body
 * @param {boolean} [hangUp] close the connection: the request body was not read in full
 */
const reply = (res, status, body, hangUp = false) => {
  res.writeHead(status, { "Content-Type": "application/json", ...(hangUp ? { Connection: "close" } : {}) });
  res.end(JSON.stringify(body), () => {
    if (hangUp) res.socket?.destroy();
  });
};

/**
 * The body as text, or the status to answer with: 413 past `maxBytes`, 408 past
 * the deadline, 400 when the client goes away. Stops reading at the first of them.
 * @param {import("node:http").IncomingMessage} req
 * @param {{ maxBytes: number, deadlineMs: number }} opts
 * @returns {Promise<{ text: string } | { status: 400 | 408 | 413 }>}
 */
export const readBody = (req, { maxBytes, deadlineMs }) =>
  new Promise((ok) => {
    /** @type {Buffer[]} */
    const parts = [];
    let n = 0;
    let settled = false;
    /** @param {{ text: string } | { status: 400 | 408 | 413 }} v */
    const settle = (v) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if ("status" in v) req.pause();
      ok(v);
    };
    const timer = setTimeout(() => settle({ status: 408 }), deadlineMs);
    req.on("data", (/** @type {Buffer} */ c) => {
      n += c.length;
      if (n > maxBytes) settle({ status: 413 });
      else parts.push(c);
    });
    req.on("end", () => settle({ text: Buffer.concat(parts).toString("utf8") }));
    req.on("error", () => settle({ status: 400 }));
    req.on("close", () => settle({ status: 400 }));
  });

const BODY_ERRORS = /** @type {const} */ ({
  400: "request body not received",
  408: "request body not received in time",
  413: "manifest too large",
});

/**
 * @param {{
 *   root: string,
 *   maxBody: number,
 *   bodyDeadlineMs: number,
 *   render: (res: import("node:http").ServerResponse, prepared: ReturnType<typeof prepare>) => Promise<void>,
 * }} opts
 * @returns {(req: import("node:http").IncomingMessage, res: import("node:http").ServerResponse) => Promise<void>}
 */
export const makeRenderRoute = ({ root, maxBody, bodyDeadlineMs, render }) => {
  let busy = false;
  return async (req, res) => {
    // Before the body: who sent it and what it claims to be.
    const refused = guard(req.headers);
    if (refused) return reply(res, refused.status, refused.body, true);
    const body = await readBody(req, { maxBytes: maxBody, deadlineMs: bodyDeadlineMs });
    if ("status" in body) return reply(res, body.status, { error: BODY_ERRORS[body.status] }, true);
    /** @type {ReturnType<typeof prepare>} */
    let prepared;
    try {
      prepared = prepare(JSON.parse(body.text), root);
    } catch (e) {
      if (e instanceof Refusal) return reply(res, e.status, e.body);
      if (e instanceof SyntaxError) return reply(res, 422, { error: "invalid manifest", field: "manifest" });
      return reply(res, 500, { error: "internal error" });
    }
    // Only now, with a whole and valid request in hand, the lock.
    if (busy) return reply(res, 409, { error: "busy" });
    busy = true;
    try {
      await render(res, prepared);
    } catch {
      // Never a value in the answer: something unplanned went wrong.
      if (!res.headersSent) reply(res, 500, { error: "internal error" });
      else res.end();
    } finally {
      busy = false;
    }
  };
};
