// node --test tests/account.test.mjs (Node.js 22.15+)
import assert from "node:assert/strict"
import { registerHooks } from "node:module"
import test from "node:test"

test("usage stays in one read-only display and clears on the next run", async (t) => {
  // ComfyUI가 제공하는 app 모듈만 대신합니다.
  const stub = "data:text/javascript,export const app = { registerExtension(ext) { this.ext = ext } }"
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier === "../../scripts/app.js") return { url: stub, shortCircuit: true }
      return next(specifier, context)
    },
  })
  t.after(() => hooks.deregister())
  const { app } = await import(stub)
  await import("../web/account.js")
  globalThis.document = {
    createElement(tag) {
      assert.equal(tag, "textarea")
      return { style: {}, setAttribute() {} }
    },
  }
  t.after(() => delete globalThis.document)
  class Node {
    size = [100, 100]
    widgets = []
    addDOMWidget(name, type, area, options) { this.widgets.push({ type, area, options }) }
    setSize(size) { this.size = size }
    setDirtyCanvas() {}
  }
  app.ext.beforeRegisterNodeDef(Node, { name: "SeoulRoute_Account" })
  const node = new Node()
  node.onExecuted({ text: ["limit", "model"] })
  const { type, area, options } = node.widgets[0]
  assert.equal(type, "seoulroute_usage")
  assert.equal(area.readOnly, true)
  assert.equal(options.serialize, false)
  assert.equal(area.value, "limit\nmodel")
  node.onExecutionStart()
  assert.equal(area.value, "")
  node.onExecuted({ text: ["updated"] })
  assert.equal(area.value, "updated")
  assert.equal(node.widgets.length, 1)
})
