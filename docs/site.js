"use strict";

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function initExamples(section) {
  const choices = [...section.querySelectorAll("[data-example]")];
  const panels = choices.map((choice) => document.getElementById(choice.getAttribute("aria-controls")));
  const replay = section.querySelector("[data-replay]");
  const status = section.querySelector("[data-example-status]");
  const outputs = panels.map((panel) => panel.querySelector("[data-output]"));
  const originalOutputs = outputs.map((output) => output.textContent);
  let selected = 0;
  let playback;

  function stopPlayback() {
    window.clearTimeout(playback);
    outputs[selected].textContent = originalOutputs[selected];
  }

  function select(index) {
    stopPlayback();
    selected = index;
    choices.forEach((choice, i) => choice.setAttribute("aria-pressed", i === index));
    panels.forEach((panel, i) => { panel.hidden = i !== index; });
    status.textContent = "";
  }

  function readSource(index = selected) {
    return panels[index].querySelector("[data-source]").textContent + "\n";
  }

  choices.forEach((choice, index) => choice.addEventListener("click", () => select(index)));
  replay.addEventListener("click", () => {
    stopPlayback();
    status.textContent = "";
    const output = outputs[selected];
    const lines = originalOutputs[selected].split("\n");
    if (reducedMotion.matches) {
      status.textContent = "VM 输出已显示";
      return;
    }

    let count = 0;
    output.textContent = "";
    function showLine() {
      output.textContent = lines.slice(0, ++count).join("\n");
      if (count < lines.length && !reducedMotion.matches) {
        playback = window.setTimeout(showLine, 260);
      } else {
        stopPlayback();
        status.textContent = "VM 输出已显示";
      }
    }
    showLine();
  });

  section.querySelector("[data-copy]").addEventListener("click", async () => {
    const index = selected;
    let message;
    try {
      await navigator.clipboard.writeText(readSource(index));
      message = "已复制源码";
    } catch {
      if (index !== selected) return;
      const range = document.createRange();
      range.selectNodeContents(panels[index].querySelector("[data-source]"));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      message = "已选中源码，可以按 Ctrl+C 或 ⌘C 复制";
    }
    if (index === selected) status.textContent = message;
  });

  section.querySelector("[data-download]").addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([readSource()], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = panels[selected].dataset.file;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  });

  select(0);
  section.querySelector("[data-example-controls]").hidden = false;
  section.querySelector("[data-example-actions]").hidden = false;
}

function initFlow(board) {
  const stages = {
    source: "读取入口 .y 文件，并按项目配置处理依赖。",
    driver: "yc 读取命令行和项目配置，选择要生成的产物。",
    frontend: "前端解析源码，完成类型推导、语义检查和重载匹配。",
    ir: "生成统一的中间表示。用 --target ir 可以把它保存为文本文件。",
    vm: "Python 虚拟机解释执行 IR，可通过调试器设置断点和单步查看。",
    native: "原生后端生成 C，按需生成 C++ 绑定，再用本机工具链编译和链接。",
  };
  const commands = {
    vm: "yc collections.y --target vm",
    native: "yc collections.y --target native --cc zig",
  };
  const controls = [...board.querySelectorAll("[data-route]")];
  const nodes = [...board.querySelectorAll("[data-step]")];
  const status = board.querySelector("[data-flow-status]");
  const command = board.querySelector("[data-flow-command]");
  let route = "vm";
  let index = -1;
  let playback;

  function path() {
    return ["source", "driver", "frontend", "ir", route];
  }

  function showStep(step) {
    index = step;
    const steps = path();
    nodes.forEach((node) => {
      const position = steps.indexOf(node.dataset.step);
      node.classList.toggle("is-current", position === index && index >= 0);
      node.classList.toggle("is-done", position >= 0 && position < index);
    });
    status.textContent = index < 0
      ? "播放完整流程，或单步查看每个阶段。"
      : (index + 1) + " / " + steps.length + " · " + stages[steps[index]];
  }

  function selectRoute(nextRoute) {
    window.clearTimeout(playback);
    route = nextRoute;
    controls.forEach((button) => button.setAttribute("aria-pressed", button.dataset.route === route));
    command.textContent = commands[route];
    showStep(-1);
  }

  controls.forEach((button) => button.addEventListener("click", () => selectRoute(button.dataset.route)));
  board.querySelector("[data-flow-next]").addEventListener("click", () => {
    window.clearTimeout(playback);
    showStep((index + 1) % path().length);
  });
  board.querySelector("[data-flow-play]").addEventListener("click", () => {
    window.clearTimeout(playback);
    const last = path().length - 1;
    if (reducedMotion.matches) {
      showStep(last);
      return;
    }
    function advance(step) {
      showStep(reducedMotion.matches ? last : step);
      if (index < last) playback = window.setTimeout(() => advance(step + 1), 470);
    }
    advance(0);
  });

  selectRoute(route);
  board.querySelector("[data-flow-controls]").hidden = false;
  board.querySelector("[data-flow-readout]").hidden = false;
}

initExamples(document.getElementById("examples"));
initFlow(document.querySelector(".flow-board"));
