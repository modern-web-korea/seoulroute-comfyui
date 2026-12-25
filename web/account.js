import { app } from "../../scripts/app.js"

// 조회 결과는 화면에만 표시합니다. 워크플로우에는 이전 계정의 한도와 모델을 저장하지 않습니다.
app.registerExtension({
  name: "SeoulRoute.Account",
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "SeoulRoute_Account") return
    const executed = nodeType.prototype.onExecuted
    const started = nodeType.prototype.onExecutionStart
    const displays = new WeakMap()
    nodeType.prototype.onExecutionStart = function (...args) {
      const area = displays.get(this)
      if (area) area.value = ""
      return started?.apply(this, args)
    }
    nodeType.prototype.onExecuted = function (message, ...args) {
      executed?.call(this, message, ...args)
      let area = displays.get(this)
      if (!area) {
        area = document.createElement("textarea")
        area.readOnly = true
        area.setAttribute("aria-label", "SeoulRoute Usage & Models")
        area.style.cssText = "width:100%;height:100%;resize:none;box-sizing:border-box;padding:8px"
        this.addDOMWidget("usage", "seoulroute_usage", area, { serialize: false })
        displays.set(this, area)
        this.setSize([Math.max(this.size[0], 440), Math.max(this.size[1], 360)])
      }
      area.value = Array.isArray(message?.text) ? message.text.join("\n") : ""
      area.scrollTop = 0
      this.setDirtyCanvas(true, true)
    }
  },
})
