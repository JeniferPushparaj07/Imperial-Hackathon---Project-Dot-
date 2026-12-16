const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "owner.html"), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

class Element {
  constructor(tag) {
    this.tag = tag;
    this.textContent = "";
    this.children = [];
    this.dataset = {};
    this.events = {};
  }
  get childElementCount() { return this.children.length; }
  addEventListener(event, handler) { this.events[event] = handler; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  set innerHTML(_) { assert.fail("Render text without parsing HTML"); }
}

function start(protocol = "http:", search = "") {
  const customer = "<img src=x onerror=alert(1)>";
  const pending = { id: 12, status: "pending_owner", customer_name: customer, total: 10, items: [{ name: "Rose", qty: 2, line_total: 10 }] };
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element("div"));
    return elements.get(id);
  };
  const calls = [];
  const state = { orders: [pending], customer, failGet: false, failPost: false };
  const context = vm.createContext({
    URLSearchParams, AbortSignal, location: { protocol, search },
    document: { getElementById: get, createElement: tag => new Element(tag) },
    setInterval: (fn, milliseconds) => {
      assert.equal(milliseconds, 3000);
      state.poll = fn;
    },
    setTimeout: () => {}, clearTimeout: () => {},
    fetch: async (url, options) => {
      calls.push({ url, options });
      if (options.method === "POST") {
        if (state.failPost) return { ok: false, status: 409, json: async () => ({ detail: "Already handled" }) };
        state.orders = [{ ...pending, status: "ready" }];
        return { ok: true, json: async () => ({}) };
      }
      if (state.failGet) throw new Error("offline");
      return { ok: true, json: async () => state.orders };
    },
  });
  vm.runInContext(script, context);
  return { get, state, calls };
}

async function test() {
  const { get, state, calls } = start();
  await state.poll();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "/api/orders");
  assert.equal(get("live").textContent, "Live · 3s");
  assert.equal(get("open-count").textContent, 1);
  assert.equal(get("revenue").textContent, "£10.00");
  assert.equal(get("best-seller").textContent, "Rose");
  const card = () => get("orders").children[0];
  const buttons = () => card().children.at(-1).children;
  assert.equal(card().children[1].textContent, state.customer);

  state.failPost = true;
  const decline = buttons()[1].events.click();
  assert.equal(buttons()[0].disabled, true);
  assert.equal(buttons()[1].disabled, true);
  await decline;
  assert.equal(calls[1].url, "/api/send");
  assert.deepEqual(JSON.parse(calls[1].options.body), { user: "owner", choice: "no:12" });
  assert.equal(calls[2].url, "/api/orders");
  assert.match(get("toast").textContent, /Already handled/);
  assert.equal(buttons()[0].disabled, false);

  state.failGet = true;
  await state.poll();
  assert.equal(get("live").textContent, "Not connected");
  assert.equal(get("orders").childElementCount, 1);
  state.failGet = false;
  await state.poll();
  assert.equal(get("message").textContent, "");

  state.failPost = false;
  await buttons()[0].events.click();
  assert.deepEqual(JSON.parse(calls[5].options.body), { user: "owner", choice: "ok:12" });
  assert.equal(calls[6].url, "/api/orders");
  assert.equal(get("toast").textContent, "Order #12 confirmed.");
  assert.equal(card().children.some(el => el.className === "actions"), false);

  state.orders = [];
  await state.poll();
  assert.equal(get("message").textContent, "No orders yet.");
  assert.equal(get("open-count").textContent, 0);

  const file = start("file:");
  await file.state.poll();
  assert.equal(file.calls[0].url, "https://aida-daniyarova5--shopagent-web.us-east.modal.run/api/orders");
  const override = start("https:", "?api=https://backend.example/");
  await override.state.poll();
  assert.equal(override.calls[0].url, "https://backend.example/api/orders");
}

test().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
