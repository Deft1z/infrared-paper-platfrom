function scrollReader(target) {
  if (!target) return;
  const pane=$("source");
  pane.scrollTop += target.getBoundingClientRect().top-pane.getBoundingClientRect().top-12;
}

function renderDocument() {
  const r=D.reader||{}, pane=$("source"), chapters=$("chapterSelect");
  const targets=[];
  function chapter(label, target) {
    if(!target||!label) return;
    targets.push(target);
    const item=option(label, String(targets.length-1));
    item.title=label; chapters.append(item);
  }
  const citation=D.tables["material.Literature_Meta"]?.rows?.[0]||D.tables["device.Literature_Meta"]?.rows?.[0];
  $("paperTitle").textContent=r.title||citation?.Title||D.paper_id;
  $("paperAuthors").textContent=list(r.authors).filter(v=>typeof v==="string").join(" · ");
  $("paperDoi").textContent=r.doi?"DOI  "+r.doi:"";
  chapter("题名与著录",$("paperFront"));
  const abstract=typeof r.abstract==="string"?r.abstract:Array.isArray(r.abstract)?r.abstract.filter(s=>typeof s==="string").join("\n"):null;
  if(abstract){
    const box=node("section",null,"abstract");
    box.append(node("h2","摘要"),node("p",abstract,"source-prose"));
    pane.append(box);chapter("摘要",box);
  }
  function addBlock(b, heading){
    const el=node("article",null,"block "+(b.source_type||"")+(heading?" heading":""));
    el.dataset.evidence=b.evidence_id;
    sourceContents(el,b,null);pane.append(el);blockElements.set(b.evidence_id,el);
    return el;
  }
  const passages=r.passages||D.blocks.map(b=>({ids:[b.evidence_id]}));
  for(const p of passages){
    let first=null;
    for(const id of list(p.ids)){
      const b=blockIndex.get(id);
      if(b){const el=addBlock(b,p.heading);first??=el;}
    }
    if(!first&&(p.text||p.table_text||p.image)){
      first=node("article",null,"block");
      if(p.text)first.append(node(p.heading?"h3":"p",p.text,"source-prose"));
      if(p.table_text)first.append(node("p",p.table_text,"source-prose"));
      if(p.image){const img=node("img");img.loading="lazy";img.src=p.image;img.alt="原文插图";first.append(img);}
      pane.append(first);
    }
    if(p.heading&&first) chapter(p.heading,first);
  }
  if(list(r.references).length){
    const section=node("details",null,"bibliography");
    section.append(node("summary","参考文献著录（"+r.references.length+" 条）"));
    const ol=node("ol");
    for(const ref of r.references) ol.append(node("li",ref));
    section.append(ol);pane.append(section);chapter("参考文献著录",section);
  }
  if(r.raw_markdown){
    const section=node("details");section.append(node("summary","完整 Markdown 转写"),node("pre",r.raw_markdown));
    pane.append(section);chapter("完整 Markdown 转写",section);
  }
  if(!abstract && !chapters.textContent.match(/abstract|摘要/i)){
    const note=node("small","源资料未单列摘要。");$("paperFront").append(note);
  }
  chapters.onchange=()=>{
    const target=targets[Number(chapters.value)];
    if(target.tagName==="DETAILS")target.open=true;
    scrollReader(target);
  };
  let scrollFrame=0;
  pane.addEventListener("scroll",()=>{
    if(scrollFrame)return;
    scrollFrame=requestAnimationFrame(()=>{
      scrollFrame=0;
      const top=pane.getBoundingClientRect().top+24;
      let current=0;
      for(let i=1;i<targets.length;i++){
        if(targets[i].getBoundingClientRect().top>top)break;
        current=i;
      }
      chapters.value=String(current);
    });
  });
  append($("sourceFiles"),link("原版 PDF",r.primary_pdf),link("原始转写",D.document),link("语料目录",D.source_path));
}

function renderOverview() {
  const tr=D.trace||{}, s=tr.summary||{}, h=$("runOverview");
  const statusNames={NEEDS_REVIEW:"待复核",COMPLETED:"已完成",FAILED:"失败",PAUSED:"已暂停"};
  $("runState").textContent=statusNames[tr.status]||tr.status||"历史执行";
  const integer=n=>Number.isFinite(n)?n.toLocaleString("zh-CN"):"未记录";
  const seconds=n=>!Number.isFinite(n)?"未记录":n>0&&n<0.001?"<0.001 ms":n<1000?
    n.toLocaleString("zh-CN",{maximumFractionDigits:3})+" ms":(n/1000).toLocaleString("zh-CN",{maximumFractionDigits:3})+" s";
  const time=v=>{
    if(v==null)return "未记录";
    const dt=new Date(typeof v==="number"?v*1000:v);
    return Number.isNaN(dt.getTime())?String(v):dt.toLocaleString("zh-CN",{hour12:false,timeZoneName:"short"});
  };
  const total=s.total_tokens??null;
  const listEl=node("div",null,"metric-list");
  const cells=[["起止历时",seconds(s.workflow_session_span_ms??s.workflow_elapsed_ms)]];
  if(s.workflow_active_ms!=null || s.workflow_pause_ms!=null){
    cells.push(["实际运行",seconds(s.workflow_active_ms)],["暂停间隔",seconds(s.workflow_pause_ms)]);
  }
  cells.push(["输入 token",integer(s.input_tokens)],["输出 token",integer(s.output_tokens)],["总 token",integer(total)],["调用记录",integer(s.call_count)],["智能体消息",integer(s.message_count)]);
  for(const [k,v] of cells){
    const box=node("div",null,"metric");box.append(node("span",k),node("strong",v));listEl.append(box);
  }
  h.append(listEl);
  const info=node("dl",null,"info-list");
  function add(k,v){info.append(node("dt",k),node("dd",v));}
  add("任务名",tr.task_name||"未登记");
  add("开始时间",time(tr.started_at));add(tr.execution?.finished_at?"结束时间":"更新于",time(tr.execution?.finished_at||tr.updated_at));
  add("文献编号",tr.paper_id||D.paper_id);
  if(tr.execution?.engine)add("编排引擎",tr.execution.engine);
  if(tr.execution?.resume_count!=null)add("恢复次数",String(tr.execution.resume_count));
  h.append(info);
  const diagram=node("div");diagram.id="executionDiagram";h.append(diagram);
  if(total==null&&s.observed_total_tokens!=null) h.append(node("small","已记录的部分 token 合计 "+integer(s.observed_total_tokens)+"。"));
  if(tr.corpus) h.append(disclosure("本次执行的文献语料与文件指纹",tr.corpus));
  if(tr.execution) h.append(disclosure("检查点与执行状态",tr.execution));
  if(tr.execution?.sessions?.length){
    h.append(node("h3","分次执行记录"));
    const names={prepare_corpus:"语料准备",plan_paper:"论文规划",extract_tasks:"专业任务抽取",finalize:"结果汇总"};
    for(const session of tr.execution.sessions){
      const box=node("details",null,"call");
      const mode=session.name==="resume"?"从检查点继续":"启动执行";
      box.append(node("summary",[mode,time(session.started_at),seconds(session.duration_ms)].join(" · ")));
      box.append(node("p","结束状态　"+(statusNames[session.status]||session.status||"未记录")));
      const ul=node("ul");
      for(const stage of list(tr.execution.stages).filter(x=>x.session_id===session.session_id)){
        ul.append(node("li",(names[stage.name]||stage.name)+" · "+seconds(stage.duration_ms)));
      }
      if(ul.children.length)box.append(ul);
      h.append(box);
    }
  }
  if(tr.run_id){
    const exportButton=node("button","下载本次执行记录（JSON）");
    exportButton.onclick=()=>{
      const calls=list(tr.calls).map(({prompt_url,response_url,...rest})=>rest);
      const blob=new Blob([JSON.stringify({...tr,calls},null,2)],{type:"application/json;charset=utf-8"});
      const a=document.createElement("a"), url=URL.createObjectURL(blob);
      a.href=url;a.download="run-"+tr.run_id+".json";a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    };
    h.append(exportButton);
  }
  if(tr.agents?.length){
    h.append(node("h3","各智能体用量"));
    const wrap=node("div",null,"gridwrap"),grid=node("table",null,"agent-totals"),head=node("tr");
    for(const text of ["智能体 / 任务","任务历时","调用累计耗时","输入","输出","总 token"])head.append(node("th",text));
    grid.append(head);
    for(const a of tr.agents){
      const row=node("tr");
      const tag=[a.agent,a.task_name].filter((x,i,v)=>x&&v.indexOf(x)===i).join(" / ");
      const name=node("td"), detail=node("details");
      detail.append(node("summary",tag));
      const agentInfo=node("dl",null,"info-list");
      for(const [key,val] of [["状态",readable(a.status)],["开始",time(a.started_at)],["结束",time(a.ended_at)],["调用",integer(a.call_count)]]){
        agentInfo.append(node("dt",key),node("dd",val));
      }
      detail.append(agentInfo);name.append(detail);row.append(name);
      for(const v of [seconds(a.elapsed_ms),seconds(a.model_duration_ms),integer(a.input_tokens),integer(a.output_tokens),integer(a.total_tokens)])row.append(node("td",v));
      grid.append(row);
    }
    wrap.append(grid);h.append(wrap);
  }
}
