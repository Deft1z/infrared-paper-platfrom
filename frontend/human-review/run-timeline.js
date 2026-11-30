document.addEventListener("DOMContentLoaded", () => {
  const data = JSON.parse(document.getElementById("runData").textContent);
  const trace = data.trace;
  if (!trace) return;
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const section = el("section", undefined, "run-diagram");
  const styles = el("style", `
    .run-diagram{margin:1em 0 1.5em;border-block:1px solid #d8dfde;padding:0 0 1em}
    .run-diagram h3{margin:1.2em 0 .6em}
    .stage-strip,.edge-list{display:flex;gap:.5em;align-items:center;flex-wrap:wrap}
    .stage-strip button,.edge-list button{padding:.35em .55em;font-size:.85em}
    .edge-list button{border-radius:6px;background:#edf5f3}
    .stage-strip span{color:#718084}
    .time-axis,.time-lane{display:grid;grid-template-columns:minmax(6rem,23%) 1fr;gap:.7em;margin:.25em 0;align-items:center}
    .time-axis small{display:flex;justify-content:space-between}.time-label{font-size:.8em;overflow-wrap:anywhere}
    .time_track{height:1.5em;position:relative;background:#f1f4f4;border-radius:.2em}
    .time_track .duration,.time_track .instant{position:absolute;min-width:5px;height:1.05em;top:.22em;padding:0;
      border:0;border-radius:3px;background:#23786e}
    .time_track .instant{border-radius:50%;background:#98692b}
    .time_track button:focus-visible{outline:2px solid #161f24}
    .run-inspector pre{max-height:19em;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
  `);
  const inspector = el("details", undefined, "run-inspector");
  const summary = el("summary", "选中事件的记录");
  const detail = el("pre");
  inspector.append(summary, detail);
  const inspect = (title, value) => {
    summary.textContent = title;
    detail.textContent = JSON.stringify(value, null, 2);
    inspector.open = true;
  };
  const control = (title, value, className) => {
    const button = el("button", title, className);
    button.type = "button";
    button.onclick = () => inspect(title, value);
    return button;
  };
  section.append(styles);
  const events = data.events || [];
  if (events.length) {
    section.append(el("h3", "执行阶段"));
    const strip = el("div", undefined, "stage-strip");
    const stageNames = {INGESTING:"读取文献",PAPER_MAP_PENDING:"等待规划",PAPER_MAP_VALIDATING:"校验规划",
      TASKS_PENDING:"任务就绪",EXTRACTING_PARALLEL:"并行抽取",COVERAGE_CHECKING:"覆盖核查",
      STAGED:"候选暂存",COMPLETED:"完成",NEEDS_REVIEW:"待复核",PAUSED:"暂停",FAILED:"失败"};
    for (const event of events) {
      if (strip.childElementCount) strip.append(el("span", "→"));
      const key = event.to || event.from;
      const stage = control(stageNames[key] || key || "状态变更", event);
      stage.title = [key,event.at].filter(Boolean).join(" · ");
      strip.append(stage);
    }
    section.append(strip);
  }
  const known = (trace.calls || []).filter(c => Number.isFinite(c.started_at) || Number.isFinite(c.ended_at));
  if (known.length) {
    section.append(el("h3", "调用时间轴"));
    const origin = Math.min(...known.map(c => c.started_at ?? c.ended_at));
    const extent = Math.max(...known.map(c => c.ended_at ?? c.started_at)) - origin;
    const percent = t => extent > 0 ? 100 * (t - origin) / extent : 0;
    const axis = el("div", undefined, "time-axis");
    const scale = el("small");
    scale.append(el("span", "0 s"), el("span", extent.toFixed(2) + " s"));
    axis.append(el("small", "距首个调用时间点"), scale);
    section.append(axis);
    for (const call of known) {
      const lane = el("div", undefined, "time-lane");
      const name = call.agent || call.response_key || "未知角色";
      const label = el("span", name, "time-label");
      const track = el("div", undefined, "time_track");
      const start = call.started_at ?? call.ended_at;
      const end = call.ended_at ?? call.started_at;
      const interval = Number.isFinite(call.started_at) && Number.isFinite(call.ended_at);
      const title = name + " · " + (interval ? (end-start).toFixed(3) + " s" : "仅记录时间点");
      const bar = control(title, call, interval ? "duration" : "instant");
      bar.textContent = "";
      bar.setAttribute("aria-label", title);
      bar.title = title;
      bar.style.left = "min(calc(100% - 5px), " + percent(start) + "%)";
      bar.style.width = interval ? Math.max(0, percent(end) - percent(start)) + "%" : "5px";
      track.append(bar);
      lane.append(label, track);
      section.append(lane);
    }
  }
  const edges = new Map();
  for (const message of trace.messages || []) {
    const key = message.sender + " → " + message.recipient;
    if (!edges.has(key)) edges.set(key, []);
    edges.get(key).push(message);
  }
  if (edges.size) {
    section.append(el("h3", "智能体通信方向"));
    const list = el("div", undefined, "edge-list");
    for (const [key, messages] of edges) {
      list.append(control(key + "（" + messages.length + " 条）", messages));
    }
    section.append(list);
  }
  if (events.length || known.length || edges.size) {
    section.append(inspector);
    (document.getElementById("executionDiagram")||document.getElementById("traceBody")).prepend(section);
  }
});
