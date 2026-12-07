// Test-only (scripts/e2e.sh --https): resolve E2E_NODE_HOSTS ("name=address,...") inside the
// Playwright Node process, mirroring Chrome's --host-resolver-rules, so route.fetch() can
// reach the stack. TLS is still verified (NODE_EXTRA_CA_CERTS holds the stack's CA root).
const dns = require("node:dns");

const hosts = Object.fromEntries(
  (process.env.E2E_NODE_HOSTS ?? "")
    .split(",")
    .filter(Boolean)
    .map((pair) => pair.split("=")),
);
const original = dns.lookup;

dns.lookup = function lookup(hostname, options, callback) {
  const address = hosts[hostname];
  if (!address) return original.call(this, hostname, options, callback);
  if (typeof options === "function") {
    callback = options;
    options = {};
  }
  if (options && options.all) return process.nextTick(callback, null, [{ address, family: 4 }]);
  return process.nextTick(callback, null, address, 4);
};

// Playwright's network stack resolves through the promise API.
const originalPromise = dns.promises.lookup;
dns.promises.lookup = async function lookup(hostname, options) {
  const address = hosts[hostname];
  if (!address) return originalPromise.call(this, hostname, options);
  const family = typeof options === "object" && options?.family ? options.family : 4;
  if (family === 6) return options?.all ? [] : Promise.reject(new Error(`no IPv6 for ${hostname}`));
  return options?.all ? [{ address, family: 4 }] : { address, family: 4 };
};
