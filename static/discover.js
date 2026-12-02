import {$,h} from "./ui.js";

const studies=[
  {title:"Frames within frames",field:"composition",value:"Frame within a frame"},
  {title:"Working with practicals",field:"lighting",value:"Practical light"},
  {title:"Negative space",field:"composition",value:"Negative space"},
  {title:"The extreme wide",field:"shot_size",value:"Extreme wide shot"},
  {title:"Backlight",field:"lighting",value:"Backlight"},
  {title:"Over the shoulder",field:"composition",value:"Over the shoulder"},
];
async function mountDiscover(el,ctx){
  el.innerHTML=`<header class="page-head"><div><h1>Discover</h1><p class="subhead">Study a visual choice across films.</p></div></header><section class="study-grid"></section>`;
  const items=await Promise.all(studies.map(async item=>{
    const query=new URLSearchParams({[item.field]:item.value,page_size:1});
    return {item,result:await ctx.api("/api/shots?"+query)};
  }));
  for(const {item,result} of items){if(!result.total)continue;
    const card=document.createElement("button");card.className="study-card";const shot=result.shots[0];
    card.innerHTML=`<img src="${h(shot.image_url)}" alt="${h(shot.description||shot.title)}"><span><strong>${h(item.title)}</strong><small>${result.total} references</small></span>`;
    card.draggable = true;
    card.ondragstart = event => {
      event.dataTransfer.setData("application/x-director-shot", shot.id);
      event.dataTransfer.effectAllowed = "copy";
    };
    card.onclick=()=>{ctx.state.filters={[item.field]:item.value};ctx.state.libraryCollection = shot.provenance_kind === "shotdeck_reference" ? "shotdeck" : "all";ctx.go("library");};$(".study-grid",el).append(card);
  }
}

export {mountDiscover};

