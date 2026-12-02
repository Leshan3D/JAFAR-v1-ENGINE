(() => {
  const $ = id => document.getElementById(id);
  let session;
  const provider=$("chat-provider"), log=$("dialogue"), progress=$("chat-progress");
  function settings(){
    const type=provider.value;
    $("provider-name").textContent=provider.selectedOptions[0].textContent;
    $("key-field").hidden=type!=="api"; $("model-field").hidden=type==="agent";
    $("provider-help").textContent={
      opencode:"Uses the locally installed opencode CLI and its existing provider login.",
      api:"Sends the conversation and engine reports to your configured API. Default: api.openai.com. The key stays in this tab and the local request.",
      agent:"Uses the trusted read-only command configured in JAFAR_CHAT_AGENT_ARGV on this computer."
    }[type];
  }
  function message(role,text){
    const box=document.createElement("article"),label=document.createElement("b"),body=document.createElement("div");
    box.className="turn "+role;label.textContent=role==="human"?"You":"JAFAR";body.textContent=text;
    box.append(label,body);log.append(box);return body;
  }
  function richText(el,text){
    el.replaceChildren();
    const lines=text.split("\n");
    for(let i=0;i<lines.length;i++){
      const cells=s=>s.trim().replace(/^\||\|$/g,"").split("|").map(c=>c.trim());
      if(lines[i].includes("|") && lines[i+1]?.includes("-") && cells(lines[i+1]).every(c=>/^:?-{2,}:?$/.test(c))){
        const wrap=document.createElement("div"),t=document.createElement("table");
        wrap.className="report-scroll";wrap.append(t);el.append(wrap);
        const row=(line,tag)=>{const tr=t.insertRow();for(const c of cells(line)){const td=document.createElement(tag);td.textContent=c;tr.append(td);}};
        row(lines[i],"th");i++;
        while(i+1<lines.length && lines[i+1].includes("|"))row(lines[++i],"td");
      }else{el.append(document.createTextNode(lines[i]+"\n"));}
    }
  }
  provider.onchange=settings;settings();
  $("new-chat").onclick=()=>{session=undefined;log.replaceChildren();progress.textContent="";};
  $("ask-form").onsubmit=async event=>{
    event.preventDefault();
    const question=$("question").value.trim();
    if(!question || $("send-chat").disabled)return;
    $("send-chat").disabled=$("new-chat").disabled=true;
    message("human",question);$("question").value="";
    let answer, text="";
    try {
      progress.textContent="Connecting…";
      const r=await fetch("/api/analyst",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({question,session,provider:provider.value,model:$("chat-model").value.trim(),
                            key:provider.value==="api"?$("chat-key").value:""})});
      if(!r.ok)throw Error((await r.json()).error || "Connection failed");
      const reader=r.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer="",finished=false;
      for(;;){
        const part=await reader.read();if(part.done)break;
        buffer+=part.value;const lines=buffer.split("\n");buffer=lines.pop();
        for(const line of lines){
          if(!line)continue;
          const item=JSON.parse(line);
          if(item.error)throw Error(item.error);
          if(item.session)session=item.session;
          if(item.status)progress.textContent=item.status;
          if(item.delta){answer??=message("assistant","");text+=item.delta;answer.textContent=text;}
          if(item.done){
            finished=true;if(answer)richText(answer,text);
            const cite=document.createElement("small");
            cite.textContent=item.source?"Engine source · "+item.source.id+" · "+item.source.time:"No engine report available";
            answer?.parentNode.append(cite);progress.textContent="";
          }
          if(log.scrollHeight-log.scrollTop-log.clientHeight<160)log.scrollTop=log.scrollHeight;
        }
      }
      if(!finished)throw Error("Connection closed before the answer finished.");
    }catch(e){progress.textContent=e.message;}
    finally{$("send-chat").disabled=$("new-chat").disabled=false;$("question").focus({preventScroll:true});}
  };
  $("question").onkeydown=e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();$("ask-form").requestSubmit();}};
})();
